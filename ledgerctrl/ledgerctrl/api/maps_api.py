"""Google Maps settings for the desk.

The browser key lives in site config, never in the code:
    bench --site <site> set-config google_maps_api_key <key>
The Address form asks for it through get_google_maps_config and loads the
Maps script only then (public/js/google_maps_loader.js). No key: no script.
"""

import frappe


@frappe.whitelist()
def get_google_maps_config():
    """{"api_key": the site's key or None}. Desk (System) users only; website
    users and guests get None."""
    user = frappe.session.user
    if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "System User":
        return {"api_key": None}
    return {"api_key": frappe.conf.get("google_maps_api_key") or None}
