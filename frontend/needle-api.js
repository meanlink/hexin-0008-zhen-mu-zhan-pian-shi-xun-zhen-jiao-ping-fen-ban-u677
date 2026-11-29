import {api, pollJob} from './http.js';

const segment = code => encodeURIComponent(code);
const post = (path, body) => api(path, {method: 'POST', body});
const put = (path, body) => api(path, {method: 'PUT', body});
const del = path => api(path, {method: 'DELETE'});

export const needle = {
  felts: () => api('/felts'),
  registerFelt: body => post('/felts', body),
  readings: code => api('/felts/' + segment(code) + '/stitches'),
  mark: (code, body) => post('/felts/' + segment(code) + '/stitches', body),
  async boundary(code) {
    const response = await post('/felts/' + segment(code) + '/boundary');
    return pollJob(response.job_id);
  },
  slips: () => api('/practice'),
  issue: body => post('/practice', body),
  verify: (code, ordinal, body) => post('/practice/' + segment(code) + '/' + ordinal + '/verify', body),
  offline: code => api('/felts/' + segment(code) + '/offline'),
  zeros: (code, group) => api('/felts/' + segment(code) + '/offline/zeros' +
    (group ? '?group_code=' + encodeURIComponent(group) : '')),
  addZero: (code, body) => post('/felts/' + segment(code) + '/offline/zeros', body),
  correctZero: (code, id, body) => put('/felts/' + segment(code) + '/offline/zeros/' + encodeURIComponent(id), body),
  removeZero: (code, id) => del('/felts/' + segment(code) + '/offline/zeros/' + encodeURIComponent(id)),
  addMeasurement: (code, body) => post('/felts/' + segment(code) + '/offline/measurements', body),
  correctMeasurement: (code, id, body) =>
    put('/felts/' + segment(code) + '/offline/measurements/' + encodeURIComponent(id), body),
  removeMeasurement: (code, id) =>
    del('/felts/' + segment(code) + '/offline/measurements/' + encodeURIComponent(id)),
  recompute: code => post('/felts/' + segment(code) + '/offline/recompute'),
  decide: (code, body) => post('/felts/' + segment(code) + '/offline/decisions', body)
};
