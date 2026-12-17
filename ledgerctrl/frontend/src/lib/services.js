import { callApi, M } from './api'

const cc = 'ledgerctrl.ledgerctrl.api.command_center_api'

export const services = {
  // command center
  summary: (frm, to, company, branch) =>
    callApi(M.commandCenter, { frm, to, company, branch }),
  liveRiders: () => callApi(M.liveRiders),
  activeDeliveries: () => callApi(M.activeDeliveries),
  availableRiders: () => callApi(M.availableRiders),
  dispatchBoard: () => callApi(M.dispatchBoard),

  // snapshots
  riderSnapshot: (rider) => callApi(M.riderSnapshot, { rider }),
  riderPerformance: (rider, frm, to) => callApi(M.riderPerformance, { rider, frm, to }),
  riderEarnings: (rider, frm, to) => callApi(M.riderEarnings, { rider, frm, to }),
  riderHistory: (rider, start = 0, limit = 50, status) =>
    callApi(M.riderHistory, { rider, start, limit, status }),
  riderTimeline: (rider, limit = 100) => callApi(M.riderTimeline, { rider, limit }),
  vehicleSnapshot: (vehicle) => callApi(M.vehicleSnapshot, { vehicle }),
  vehiclePerformance: (vehicle, frm, to) => callApi(M.vehiclePerformance, { vehicle, frm, to }),
  deliverySnapshot: (delivery_job) => callApi(M.deliverySnapshot, { delivery_job }),
  deliveryRoute: (delivery_job) => callApi(M.deliveryRoute, { delivery_job }),

  // dispatch actions
  assignDelivery: (delivery_job, rider, vehicle) =>
    callApi(M.assignDelivery, { delivery_job, rider, vehicle }),
  unassignDelivery: (delivery_job, reason) =>
    callApi(M.unassignDelivery, { delivery_job, reason }),
  reassignDelivery: (delivery_job, rider, reason) =>
    callApi(M.reassignDelivery, { delivery_job, rider, reason }),
  markItemsReturned: (delivery_job, notes) => callApi(M.markItemsReturned, { delivery_job, notes }),
  setRiderAvailability: (rider, status, notes) =>
    callApi(M.setRiderAvailability, { rider, status, notes }),
  mapDefaults: () => callApi(M.mapDefaults),
  dashboardMetrics: (company) => callApi(M.dashboardMetrics, { company: company || undefined }),
  allowWithoutCode: (delivery_job, reason) => callApi(M.allowWithoutCode, { delivery_job, reason }),
  deliverySettings: () => callApi(M.deliverySettings),
  updateDeliverySettings: (values) => callApi(M.updateDeliverySettings, { values: JSON.stringify(values) }),
  cancelDelivery: (delivery_job, reason) => callApi(M.cancelDelivery, { delivery_job, reason }),
  redispatchDelivery: (delivery_job, reason) => callApi(M.redispatchDelivery, { delivery_job, reason }),
  markReturned: (delivery_job, notes) => callApi(M.markReturned, { delivery_job, notes }),
  acknowledgeDnCancelled: (delivery_job, notes) => callApi(M.acknowledgeDnCancelled, { delivery_job, notes }),

  // riders and vehicles
  fleetOptions: () => callApi(M.fleetOptions),
  riderDetails: (rider) => callApi(M.riderDetails, { rider }),
  vehicleDetails: (vehicle) => callApi(M.vehicleDetails, { vehicle }),
  createRider: (values) => callApi(M.createRider, { values: JSON.stringify(values) }),
  updateRider: (rider, values) => callApi(M.updateRider, { rider, values: JSON.stringify(values) }),
  createVehicle: (values) => callApi(M.createVehicle, { values: JSON.stringify(values) }),
  updateVehicle: (vehicle, values) => callApi(M.updateVehicle, { vehicle, values: JSON.stringify(values) }),

  // delivery equipment
  getAsset: (asset) => callApi(M.getAsset, { asset }),
  assetOptions: () => callApi(M.assetOptions),
  createAsset: (values) => callApi(M.createAsset, { values: JSON.stringify(values) }),
  updateAsset: (asset, values) => callApi(M.updateAsset, { asset, values: JSON.stringify(values) }),
  assetAction: (asset, action, { rider, vehicle, condition, reason, confirm } = {}) =>
    callApi(M.assetAction, { asset, action, rider: rider || undefined, vehicle: vehicle || undefined,
      condition: condition || undefined, reason: reason || undefined, confirm: confirm ? 1 : 0 }),

  // delivery runs
  getRun: (run) => callApi(M.getRun, { run }),
  previewRun: (jobs, vehicle) => callApi(M.previewRun, { jobs: JSON.stringify(jobs), vehicle: vehicle || undefined }),
  runCandidates: () => callApi(M.runCandidates),
  openRuns: (date) => callApi(M.openRuns, { date: date || undefined }),
  runOptions: (run) => callApi(M.runOptions, { run: run || undefined }),
  saveRun: ({ run, batch_date, rider, vehicle, jobs, notes }) =>
    callApi(M.saveRun, { run: run || undefined, batch_date, rider: rider || '', vehicle: vehicle || '', jobs: JSON.stringify(jobs), notes }),
  dispatchRun: (run, confirm) => callApi(M.dispatchRun, { run, confirm: confirm ? 1 : 0 }),
  addJobsToRun: (run, jobs, confirm) =>
    callApi(M.addJobsToRun, { run, jobs: JSON.stringify(jobs), confirm: confirm ? 1 : 0 }),
  removeJobFromRun: (run, delivery_job, reason) => callApi(M.removeJobFromRun, { run, delivery_job, reason }),
  cancelRun: (run, reason) => callApi(M.cancelRun, { run, reason }),

  // analytics
  deliveryAnalytics: (frm, to, filters = {}) =>
    callApi(M.deliveryAnalytics, { frm, to, ...filters }),
  riderAnalytics: (frm, to, filters = {}) =>
    callApi(M.riderAnalytics, { frm, to, ...filters }),
  fleetAnalytics: (frm, to, filters = {}) =>
    callApi(M.fleetAnalytics, { frm, to, ...filters }),
  geographicAnalytics: (frm, to, filters = {}) =>
    callApi(M.geographicAnalytics, { frm, to, ...filters }),

  // generic lists
  listDoctype: ({ doctype, filters, fields, orderBy, start = 0, limit = 50, orFilters }) =>
    callApi(M.listDoctype, {
      doctype,
      filters: filters ? JSON.stringify(filters) : undefined,
      fields,
      order_by: orderBy,
      limit_start: start,
      limit_page_length: limit,
      or_filters: orFilters ? JSON.stringify(orFilters) : undefined,
    }),
  doctypeFields: (doctype) => callApi(M.doctypeFields, { doctype }),
  filterOptions: (doctype, field) => callApi(M.filterOptions, { doctype, field }),

  // auth
  login: (usr, passwd) =>
    callApi(M.login, { usr, passwd, use_jwt: true, device_info: 'Fleet Command Center Web' }, { auth: false }),
  sessionContext: () => callApi(M.sessionContext),
  companySettings: () => callApi(M.companySettings),
  updateCompanySettings: (company, values) =>
    callApi(M.updateCompanySettings, { company, values: JSON.stringify(values) }),
  sessionLogin: () =>
    callApi(M.sessionLogin, { device_info: 'Fleet Command Center Web' }, { auth: false }),
  logout: (refresh_token_str) =>
    callApi(M.logout, { refresh_token_str, logout_all: false }, { auth: false }),
}
