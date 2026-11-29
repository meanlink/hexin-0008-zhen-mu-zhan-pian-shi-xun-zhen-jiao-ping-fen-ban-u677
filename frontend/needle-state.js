import {esc} from './ui.js';

export const patterns = Object.freeze({straight: '直线', curve: '弧线'});
export const cohorts = Object.freeze({reference: '基准', exercise: '练习'});
export const labels = Object.freeze({normal: '确认正常', unchecked: '待回看', transition: '容许过渡'});
export const disposition = Object.freeze({exempt: '过渡豁免', candidate: '建议回看', usual: '边界以内'});
export const slips = Object.freeze({assigned: '待复练', verified: '已核销'});
export const mergeStatus = Object.freeze({ready: '已扣零偏', raw: '缺归零·存原值', invalid: '扣零偏后无拉力'});
export const needleStatus = Object.freeze({
  decided: '教师已选定', determined: '唯一有效量测', disputed: '待教师选定',
  reopened: '已重开裁定', raw: '缺归零·未送分', no_measurement: '暂无离线量测'
});
let current = 'F-11';

export function selectFelt(code) { current = code; }
export function activeFelt() { return current; }

export function options(rows, selected = current) {
  return rows.map(row => '<option value="' + esc(row.code) + '"' + (row.code === selected ? ' selected' : '') +
    '>' + esc(row.code + ' / ' + row.lesson) + '</option>').join('');
}
