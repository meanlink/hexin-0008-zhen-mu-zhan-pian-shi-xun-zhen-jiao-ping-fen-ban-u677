import {needle} from '../needle-api.js';
import {mergeStatus, needleStatus} from '../needle-state.js';
import {action} from '../needle-form.js';
import {can, esc, flash, tag} from '../ui.js';

const moment = value => value ? esc(String(value).slice(0, 16).replace('T', ' ')) : '—';

function localNow() {
  const now = new Date();
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
  return now.toISOString().slice(0, 16);
}

const statusTone = {decided: 'usual', determined: 'usual', disputed: 'candidate',
  reopened: 'candidate', raw: 'exempt', no_measurement: 'exempt'};

function zerosPanel(model) {
  if (!model.groups.length) return '';
  return `<h4>同组归零读数</h4><p class="muted">零偏按实测时刻在同组前后两次读数之间插值。</p>` +
    model.groups.map(group => {
      const rows = model.zeros.filter(zero => zero.group_code === group);
      return `<details class="zero-group"><summary>${esc(group)} · ${rows.length} 次归零</summary>
        ${rows.length ? `<div class="mini-table">${rows.map(zero => `<div class="mini-row">
          <span>${moment(zero.read_at)}</span><span>${esc(zero.tension_zero_n)} N</span>
          <span class="muted">${esc(zero.recorded_by)}</span>
          ${can('operator', 'admin') ? `<span class="row-actions">
            <button type="button" class="ghost" data-zero-edit="${esc(zero.id)}">更正</button>
            <button type="button" class="ghost" data-zero-del="${esc(zero.id)}">删除</button></span>` : ''}
          <form hidden data-zero-form="${esc(zero.id)}">
            <label>时刻<input type="datetime-local" name="read_at" value="${moment(zero.read_at)}" required></label>
            <label>零偏 N<input type="number" name="tension_zero_n" step=".01" value="${esc(zero.tension_zero_n)}" required></label>
            <button type="submit">保存更正</button><p role="status" data-status hidden></p>
          </form></div>`).join('')}</div>` : '<p class="empty">该组还没有归零读数。</p>'}</details>`;
    }).join('');
}

function zeroForm(model) {
  if (!can('operator', 'admin')) return '';
  return `<form id="add-zero" class="control-line">
    <label>小组<input name="group_code" list="zero-groups" maxlength="24" required
      value="${esc(model.groups[0] ?? '')}" placeholder="如 一组"></label>
    <datalist id="zero-groups">${model.groups.map(group => '<option value="' + esc(group) + '">').join('')}</datalist>
    <label>实测时刻<input type="datetime-local" name="read_at" value="${localNow()}" required></label>
    <label>拉力零偏 N<input type="number" name="tension_zero_n" step=".01" value="0" required></label>
    <button type="submit">补录归零</button><p role="status" data-status hidden></p></form>`;
}

function measurementForm(model) {
  if (!can('operator', 'admin')) return '';
  const next = model.needles.length ? Math.max(...model.needles.map(row => row.ordinal)) + 1 : 1;
  return `<form id="add-measurement" class="order-slip"><h4>补录针脚量测</h4>
    <label>小组<input name="group_code" list="zero-groups" maxlength="24" required
      value="${esc(model.groups[0] ?? '')}"></label>
    <label>针号<input type="number" name="ordinal" min="1" max="100" value="${next}" required></label>
    <label>实测时刻<input type="datetime-local" name="measured_at" value="${localNow()}" required></label>
    <label>节距 mm<input type="number" name="pitch_mm" min=".01" max="35" step=".01" value="5" required></label>
    <label>偏移 mm<input type="number" name="offset_mm" min="-20" max="20" step=".01" value="0" required></label>
    <label>拉力 N<input type="number" name="tension_n" min=".01" max="10" step=".01" value="1" required></label>
    <label>人工标记<select name="label"><option value="unchecked">待回看</option>
      <option value="transition">容许过渡</option></select></label>
    <label>备注<input name="note" maxlength="200"></label>
    <button type="submit">合并量测</button><p role="status" data-status hidden></p></form>`;
}

function candidateRow(model, needleRow, candidate) {
  const selected = candidate.measurement_id === needleRow.selected_measurement_id;
  return `<li class="${selected ? 'chosen' : ''}">
    <span class="mini-head">${esc(candidate.group_code)} · ${moment(candidate.measured_at)}
      ${tag(mergeStatus[candidate.status] ?? candidate.status, candidate.status)}${selected ? tag('已选项', 'usual') : ''}</span>
    <span>节距 ${esc(candidate.pitch_mm)} · 偏移 ${esc(candidate.offset_mm)} · 原拉力 ${esc(candidate.tension_n)}</span>
    <span>有效拉力 ${candidate.effective_tension_n == null ? '—（原值留存）' : esc(candidate.effective_tension_n.toFixed(4))} N</span>
    ${candidate.reason ? `<span class="muted">${esc(candidate.reason)}</span>` : ''}
    ${can('operator', 'admin') ? `<form data-measurement-edit="${esc(candidate.measurement_id)}" hidden>
      <label>节距 mm<input type="number" name="pitch_mm" step=".01" value="${esc(candidate.pitch_mm)}" required></label>
      <label>偏移 mm<input type="number" name="offset_mm" step=".01" value="${esc(candidate.offset_mm)}" required></label>
      <label>拉力 N<input type="number" name="tension_n" step=".01" value="${esc(candidate.tension_n)}" required></label>
      <label>时刻<input type="datetime-local" name="measured_at" value="${moment(candidate.measured_at)}" required></label>
      <button type="submit">保存更正</button><p role="status" data-status hidden></p></form>
      <span class="row-actions"><button type="button" class="ghost" data-measurement-edit-open="${esc(candidate.measurement_id)}">更正</button>
      <button type="button" class="ghost" data-measurement-del="${esc(candidate.measurement_id)}">删除</button></span>` : ''}
  </li>`;
}

function needleBlock(model, needleRow) {
  const candidates = needleRow.candidates;
  const valid = candidates.filter(row => row.is_candidate);
  const canDecide = can('admin') && valid.length > 1 &&
    (needleRow.status === 'disputed' || needleRow.status === 'reopened');
  const score = needleRow.score;
  return `<article class="needle-merge" data-ordinal="${esc(needleRow.ordinal)}">
    <header><strong>针 ${esc(needleRow.ordinal)}</strong>${tag(needleStatus[needleRow.status] ?? needleRow.status,
      statusTone[needleRow.status] ?? '')}
      ${score ? '<span class="muted">分数 ' + esc(score.score.toFixed(4)) + ' · ' + esc(score.disposition) + '</span>' : ''}
      ${needleRow.decision?.stale ? '<span class="muted">旧裁定已留档，待按最新候选重判</span>' : ''}</header>
    ${candidates.length ? `<ul class="candidates">${candidates.map(row => candidateRow(model, needleRow, row)).join('')}</ul>` :
      '<p class="empty">暂无离线量测。</p>'}
    ${needleRow.archives.length ? `<details class="archive"><summary>留档裁定 ${needleRow.archives.length}</summary>
      ${needleRow.archives.map(row => `<p>${moment(row.archived_at)} · ${esc(row.status)} · ${esc(row.reason)} · 原选 ${esc(row.measurement_id.slice(0, 8))}</p>`).join('')}
      </details>` : ''}
    ${canDecide ? `<form class="decide-line" data-decide="${esc(needleRow.ordinal)}">
      <input type="hidden" name="candidate_hash" value="${esc(needleRow.candidate_hash)}">
      <input type="hidden" name="ordinal" value="${esc(needleRow.ordinal)}">
      <label>选定有效量测<select name="measurement_id">${valid.map(row => '<option value="' +
        esc(row.measurement_id) + '">' + esc(row.group_code + ' · ' + String(row.measured_at).slice(11, 16) +
        ' · ' + row.pitch_mm + '/' + row.offset_mm) + '</option>').join('')}</select></label>
      <button type="submit">裁定此针</button><p role="status" data-status hidden></p></form>` : ''}
  </article>`;
}

export function offlinePanel(model) {
  return `<section id="offline-merge" class="review-sheet offline-merge">
    <h3>${esc(model.felt)} · 课后合并</h3>
    <p>离线量测按小组归集，扣掉同组拉力零偏后再合并。缺前后归零读数的量测存原值、不送模型；
    同一针有效量测数值不一致时等教师选定。候选有增减或数值变化会重开裁定，旧裁定只留档。</p>
    ${zerosPanel(model)}
    ${zeroForm(model)}
    <div class="merge-body"><div>${model.needles.length ? model.needles.map(row => needleBlock(model, row)).join('') :
      '<p class="empty">本毡还没有离线量测。</p>'}</div>${measurementForm(model)}</div>
    ${can('operator', 'admin') ? `<form id="recompute-merge" class="control-line">
      <button type="submit">按最新记录重算</button><p role="status" data-status hidden></p></form>` : ''}
  </section>`;
}

export function wireOffline(root, code, reload) {
  const panel = root.querySelector('#offline-merge');
  if (!panel) return;

  panel.querySelectorAll('[data-zero-edit]').forEach(button => {
    button.onclick = () => { panel.querySelector('[data-zero-form="' + button.dataset.zeroEdit + '"]').hidden = false; };
  });
  panel.querySelectorAll('[data-zero-form]').forEach(form => action(form, async body => {
    await needle.correctZero(code, form.dataset.zeroForm, body);
    await reload();
  }));
  panel.querySelectorAll('[data-zero-del]').forEach(button => {
    button.onclick = async () => {
      try { await needle.removeZero(code, button.dataset.zeroDel); await reload(); }
      catch (error) { flash(panel, error.message, 'error'); }
    };
  });
  panel.querySelectorAll('[data-measurement-edit-open]').forEach(button => {
    button.onclick = () => {
      panel.querySelector('[data-measurement-edit="' + button.dataset.measurementEditOpen + '"]').hidden = false;
    };
  });
  panel.querySelectorAll('[data-measurement-edit]').forEach(form => action(form, async body => {
    await needle.correctMeasurement(code, form.dataset.measurementEdit, body);
    await reload();
  }));
  panel.querySelectorAll('[data-measurement-del]').forEach(button => {
    button.onclick = async () => {
      try { await needle.removeMeasurement(code, button.dataset.measurementDel); await reload(); }
      catch (error) { flash(panel, error.message, 'error'); }
    };
  });

  const zero = panel.querySelector('#add-zero');
  action(zero, async body => {
    await needle.addZero(code, body);
    await reload('归零读数已补录，受影响的量测已重算');
  });
  const measurement = panel.querySelector('#add-measurement');
  action(measurement, async body => {
    const result = await needle.addMeasurement(code, body);
    await reload('第 ' + result.ordinal + ' 针量测已合并');
  });
  const recompute = panel.querySelector('#recompute-merge');
  action(recompute, async () => {
    await needle.recompute(code);
    await reload('已按最新记录重算');
  });
  panel.querySelectorAll('[data-decide]').forEach(form => action(form, async body => {
    try {
      await needle.decide(code, {...body, ordinal: Number(body.ordinal)});
      await reload('第 ' + body.ordinal + ' 针已按选定量测判分');
    } catch (error) {
      if (error.status === 409) { await reload(); flash(panel, error.message, 'error'); }
      else throw error;
    }
  }));
}
