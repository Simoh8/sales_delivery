// One rule for every "assign to rider" dropdown (Dispatch Board and the
// delivery snapshot's Reassign dialog). The server enforces the same rules;
// this only explains them up front.
import { availabilityLabel } from './status'

const NOT_ASSIGNABLE = new Set(['Offline', 'On Break', 'Unavailable'])

/**
 * Whether a rider can be picked for `job`, and the text shown after the name.
 * job: { delivery_batch, rider_profile } (rider_profile only when reassigning).
 */
export function riderOption(r, job = {}) {
  const status = r.availability_status || 'Offline'
  if (job.rider_profile && r.rider === job.rider_profile) {
    return { disabled: true, suffix: 'current rider' }
  }
  if (NOT_ASSIGNABLE.has(status)) {
    return { disabled: true, suffix: availabilityLabel(status).toLowerCase() }
  }
  // Expired driving licence: refused by the server too (fleet.check_date).
  if (r.licence?.state === 'expired') return { disabled: true, suffix: 'licence expired' }
  const soon = r.licence?.state === 'soon' ? `licence expires in ${r.licence.days} day${r.licence.days === 1 ? '' : 's'}` : ''
  // Jobs in a Delivery Run are exempt from the one-active-job rule.
  if (!job.delivery_batch && r.can_take_standalone === false) {
    return { disabled: true, suffix: 'has active job' }
  }
  if (status === 'Busy') return { disabled: false, suffix: soon ? `busy, ${soon}` : 'busy' }
  return { disabled: false, suffix: soon }
}

/** Selectable riders first, then disabled ones; each by name. */
export function sortRiderOptions(riders, job = {}) {
  return (riders || [])
    .map(r => ({ r, opt: riderOption(r, job) }))
    .sort((a, b) => (a.opt.disabled - b.opt.disabled)
      || (a.r.rider_name || '').localeCompare(b.r.rider_name || ''))
}

/** "Rider A — has active job" */
export function riderOptionLabel(r, opt, extra = '') {
  return `${r.rider_name}${extra}${opt.suffix ? ` — ${opt.suffix}` : ''}`
}
