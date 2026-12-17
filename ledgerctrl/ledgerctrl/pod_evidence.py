"""Proof-of-delivery evidence: photo and signature uploads, and item
quantities for partial deliveries.

Uploads are private Files attached to the Delivery Job, named
pod-{photo|signature}-{job}-{random}.{ext}. They are re-saved with Pillow,
which drops EXIF (location, device) and downscales photos.
"""

import io
import json
import secrets
from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime

from ledgerctrl.ledgerctrl import lifecycle as lc

PHOTO = "photo"
SIGNATURE = "signature"
KINDS = (PHOTO, SIGNATURE)
MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_PHOTOS = 3
MAX_UPLOADS_PER_ARRIVAL = 10
MAX_PHOTO_SIDE = 1600
QUALITY = 85
ORPHAN_DAYS = 7
FILE_PREFIX = "pod-"
FILE_TYPES = {"jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
EXTENSIONS = {"jpeg": "jpg", "png": "png", "webp": "webp"}


def _err(http, error, message, **extra):
    return lc.ApiError(http, error, message, **extra)


# --- upload ---------------------------------------------------------------------


def sniff(content):
    """jpeg / png / webp from the file's bytes (never its name or declared type)."""
    if content[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if content[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "webp"
    return None


def process_image(content, kind):
    """Check the image, then re-save it: EXIF dropped (orientation applied
    first), photos downscaled to MAX_PHOTO_SIDE on the longest side.
    Returns (bytes, format)."""
    fmt = sniff(content)
    if not fmt or (kind == SIGNATURE and fmt != "png"):
        allowed = "PNG" if kind == SIGNATURE else "JPEG, PNG or WebP"
        raise _err(422, "file_type_not_allowed", _("Only {0} images are accepted").format(allowed))

    from PIL import Image, ImageOps

    try:
        with Image.open(io.BytesIO(content)) as probe:
            probe.verify()
        img = Image.open(io.BytesIO(content))
        img.load()
    except Exception:
        raise _err(422, "file_type_not_allowed", _("The file is not a readable image"))

    img = ImageOps.exif_transpose(img)
    if kind == PHOTO:
        img.thumbnail((MAX_PHOTO_SIDE, MAX_PHOTO_SIDE))  # never enlarges

    out = io.BytesIO()
    if fmt == "jpeg":
        img.convert("RGB").save(out, "JPEG", quality=QUALITY, optimize=True)
    elif fmt == "webp":
        img.save(out, "WEBP", quality=QUALITY)
    else:
        img.save(out, "PNG", optimize=True)
    return out.getvalue(), fmt


def read_upload(file_storage):
    """Bytes of an uploaded file, refusing anything over MAX_FILE_BYTES."""
    if file_storage is None:
        raise _err(422, "file_required", _("Attach the image in the 'file' field"))
    if isinstance(file_storage, (bytes, bytearray)):
        content = bytes(file_storage)
    else:
        content = file_storage.stream.read(MAX_FILE_BYTES + 1)
    if not content:
        raise _err(422, "file_required", _("The file is empty"))
    if len(content) > MAX_FILE_BYTES:
        raise _err(422, "file_too_large", _("Images must be 5 MB or smaller"))
    return content


def _uploads_this_arrival(job):
    filters = {"attached_to_doctype": "Delivery Job", "attached_to_name": job.name,
               "file_name": ["like", f"{FILE_PREFIX}%"]}
    if job.arrived_at:
        filters["creation"] = [">=", job.arrived_at]
    return frappe.db.count("File", filters)


def save_upload(job, kind, file_storage):
    """Validate and store one evidence image for an Arrived job (rider already checked)."""
    if kind not in KINDS:
        raise _err(422, "validation_error", _("kind must be photo or signature"))
    if job.status != lc.ARRIVED:
        frappe.throw(
            _("Photos and signatures can only be added once the rider has arrived (this delivery is {0})")
            .format(job.status),
            lc.InvalidTransitionError,
        )
    content = read_upload(file_storage)
    if _uploads_this_arrival(job) >= MAX_UPLOADS_PER_ARRIVAL:
        raise _err(409, "upload_limit",
                   _("Too many uploads for this delivery ({0}). Use the ones already uploaded.")
                   .format(MAX_UPLOADS_PER_ARRIVAL))
    data, fmt = process_image(content, kind)
    file_name = f"{FILE_PREFIX}{kind}-{job.name}-{secrets.token_hex(6)}.{EXTENSIONS[fmt]}"
    f = frappe.get_doc({
        "doctype": "File",
        "file_name": file_name,
        "attached_to_doctype": "Delivery Job",
        "attached_to_name": job.name,
        "is_private": 1,
        "content": data,
    }).insert(ignore_permissions=True)
    return {"ok": True, "file_url": f.file_url, "file_name": f.file_name, "kind": kind,
            "size": len(data), "content_type": FILE_TYPES[fmt]}


# --- proof of delivery inputs ----------------------------------------------------


def parse_list(value):
    """A list, or a JSON string of one (form posts), or a single string."""
    if value in (None, "", []):
        return []
    if isinstance(value, str):
        value = value.strip()
        if value.startswith("["):
            try:
                value = json.loads(value)
            except ValueError:
                raise _err(422, "validation_error", _("Invalid JSON list"))
        else:
            return [value]
    if not isinstance(value, (list, tuple)):
        raise _err(422, "validation_error", _("Expected a list"))
    return list(value)


def check_files(job_name, urls, kind):
    """Each URL must be a private evidence file of `kind` attached to this
    job and uploaded by the current user. (Frappe reuses one file URL for
    identical content, so match on every condition, not on the URL alone.)"""
    for url in urls:
        ok = isinstance(url, str) and frappe.db.exists("File", {
            "file_url": url,
            "is_private": 1,
            "owner": frappe.session.user,
            "attached_to_doctype": "Delivery Job",
            "attached_to_name": job_name,
            "file_name": ["like", f"{FILE_PREFIX}{kind}-%"],
        })
        if not ok:
            raise _err(422, "file_invalid",
                       _("{0} is not a {1} you uploaded for this delivery").format(url, kind))
    return urls


def evidence(job, photo_urls, signature_url):
    """Validated (photos, signature) for this completion, enforcing Delivery Settings."""
    photos = [u for u in parse_list(photo_urls) if u]
    if len(set(photos)) != len(photos):
        raise _err(422, "file_invalid", _("The same photo was sent twice"))
    if len(photos) > MAX_PHOTOS:
        raise _err(422, "too_many_photos", _("At most {0} photos").format(MAX_PHOTOS))
    check_files(job.name, photos, PHOTO)
    signature = (signature_url or "").strip() or None
    if signature:
        check_files(job.name, [signature], SIGNATURE)
    settings = frappe.get_cached_doc("Delivery Settings")
    if cint(settings.require_photograph) and not photos:
        raise _err(422, "photo_required", _("Take at least one photo of the delivered goods."))
    if cint(settings.require_signature) and not signature:
        raise _err(422, "signature_required", _("Ask the customer to sign."))
    return photos, signature


def item_quantities(job, outcome, items):
    """Per-item delivered / undelivered quantities for the outcome.

    Partially Delivered: `items` must list every Delivery Job Item exactly
    once with 0 <= delivered_qty <= qty, some delivered but not all.
    Delivered: everything is delivered (an `items` list, if sent, must say so).
    """
    rows = {d.name: d for d in job.items}
    given = parse_list(items)
    precision = 6

    if outcome == lc.PARTIALLY_DELIVERED and (not given or not rows):
        raise _err(422, "items_required", _(
            "List every item with its delivered quantity for a partial delivery"
            if rows else "This delivery has no items; use Delivered or fail it"))

    delivered = {name: flt(d.qty, precision) for name, d in rows.items()}
    if given:
        seen = set()
        for entry in given:
            if not isinstance(entry, dict):
                raise _err(422, "items_invalid", _("Each item must be {item, delivered_qty}"))
            name = entry.get("item")
            if name not in rows:
                raise _err(422, "items_invalid", _("Unknown item row {0}").format(name))
            if name in seen:
                raise _err(422, "items_invalid", _("Item row {0} is listed twice").format(name))
            seen.add(name)
            try:
                qty = flt(entry.get("delivered_qty"), precision)
                float(entry.get("delivered_qty"))
            except (TypeError, ValueError):
                raise _err(422, "items_invalid", _("delivered_qty for {0} must be a number").format(name))
            if qty < 0 or qty > flt(rows[name].qty, precision):
                raise _err(422, "items_invalid", _("delivered_qty for {0} ({1}) must be between 0 and {2}")
                           .format(rows[name].item_name or name, qty, rows[name].qty))
            delivered[name] = qty
        missing = set(rows) - seen
        if missing:
            raise _err(422, "items_invalid", _("Every item must be listed; missing: {0}")
                       .format(", ".join(sorted(missing))))

    total_delivered = sum(delivered.values())
    all_delivered = all(delivered[n] == flt(rows[n].qty, precision) for n in rows)
    if outcome == lc.PARTIALLY_DELIVERED:
        if total_delivered <= 0:
            raise _err(422, "not_partial", _("Nothing was delivered: fail the delivery instead"))
        if all_delivered:
            raise _err(422, "not_partial", _("Everything was delivered: use outcome Delivered"))
    elif not all_delivered:
        raise _err(422, "not_partial",
                   _("Some items weren't delivered: use outcome Partially Delivered"))

    return [{
        "job_item": name, "item_code": d.item_code, "item_name": d.item_name, "uom": d.uom,
        "qty": d.qty, "delivered_qty": delivered[name],
        "undelivered_qty": flt(flt(d.qty, precision) - delivered[name], precision),
    } for name, d in rows.items()]


def apply_item_quantities(job_name, lines, outcome):
    """Write delivered / undelivered quantities on the job items (and the
    return status) before the transition, so availability sees them."""
    for line in lines:
        frappe.db.set_value("Delivery Job Item", line["job_item"],
                            {"delivered_qty": line["delivered_qty"], "undelivered_qty": line["undelivered_qty"]},
                            update_modified=False)
    pending = outcome == lc.PARTIALLY_DELIVERED and any(l["undelivered_qty"] > 0 for l in lines)
    frappe.db.set_value("Delivery Job", job_name, "return_status",
                        lc.RETURN_PENDING if pending else None, update_modified=False)


# --- housekeeping -----------------------------------------------------------------


def cleanup_orphan_uploads():
    """Daily: delete evidence uploads older than ORPHAN_DAYS that no Proof of
    Delivery uses (abandoned completions, retries)."""
    cutoff = now_datetime() - timedelta(days=ORPHAN_DAYS)
    files = frappe.get_all(
        "File",
        filters={"attached_to_doctype": "Delivery Job", "file_name": ["like", f"{FILE_PREFIX}%"],
                 "creation": ["<", cutoff]},
        fields=["name", "file_url"],
    )
    if not files:
        return 0
    used = set(frappe.get_all("Proof of Delivery Photo", filters={"file_url": ["in", [f.file_url for f in files]]},
                              pluck="file_url"))
    used |= set(frappe.get_all("Proof of Delivery", filters={"customer_signature": ["in", [f.file_url for f in files]]},
                               pluck="customer_signature"))
    deleted = 0
    for f in files:
        if f.file_url in used:
            continue
        frappe.delete_doc("File", f.name, ignore_permissions=True, force=True)
        deleted += 1
    frappe.db.commit()
    return deleted
