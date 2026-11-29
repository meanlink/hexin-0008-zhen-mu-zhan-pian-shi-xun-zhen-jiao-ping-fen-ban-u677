"""课后合并：同组归零读数插值、拉力零偏扣除、候选裁定与重算。

离线量测按小组记录，组内以实测时刻前后两次归零读数线性插值出零偏。
缺前后读数的量测先按原值留存，不送模型判分；同一针有多份有效量测且
数值不一致时，等待教师选定其中一份。候选集合或数值变化会重开裁定，
重开前依据旧量测的裁定只留档，处于待定状态的针不产生新分数。
"""
from datetime import datetime, timezone
from hashlib import sha256
from json import dumps, loads
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from infra.auth import access
from infra.db import tx
from needle.boundary import Boundary
from needle.ledger import felt, reference_rows

router = APIRouter(prefix="/felts")

PRECISION = 6
READY = "ready"
RAW = "raw"
INVALID = "invalid"


class ZeroInput(BaseModel):
    group_code: str = Field(min_length=1, max_length=24)
    read_at: datetime
    tension_zero_n: float = Field(ge=-10, le=10)


class ZeroPatch(BaseModel):
    read_at: datetime | None = None
    tension_zero_n: float | None = Field(default=None, ge=-10, le=10)


class MeasurementInput(BaseModel):
    group_code: str = Field(min_length=1, max_length=24)
    ordinal: int = Field(ge=1, le=100)
    pitch_mm: float = Field(gt=0, le=35)
    offset_mm: float = Field(ge=-20, le=20)
    tension_n: float = Field(gt=0, le=10)
    measured_at: datetime
    label: Literal["unchecked", "transition"] = "unchecked"
    note: str | None = Field(default=None, max_length=200)


class MeasurementPatch(BaseModel):
    pitch_mm: float | None = Field(default=None, gt=0, le=35)
    offset_mm: float | None = Field(default=None, ge=-20, le=20)
    tension_n: float | None = Field(default=None, gt=0, le=10)
    measured_at: datetime | None = None
    label: Literal["unchecked", "transition"] | None = None
    note: str | None = Field(default=None, max_length=200)


class DecisionInput(BaseModel):
    ordinal: int = Field(ge=1, le=100)
    measurement_id: str = Field(min_length=1, max_length=32)
    candidate_hash: str = Field(min_length=1, max_length=64)


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _naive(value):
    """统一到秒级、无时区的时刻，和数据库 DATETIME 的精度一致。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(microsecond=0)


def _group(value):
    label = value.strip()
    if not label:
        raise HTTPException(422, "请填写小组名称")
    return label


def bracket(readings, measured_at):
    """返回实测时刻前后最近两次归零读数；任一侧缺失即为 None。"""
    before = after = None
    for row in readings:
        at = row["read_at"]
        if at <= measured_at:
            before = row
        if at >= measured_at and after is None:
            after = row
    if before is None or after is None:
        return None
    return before, after


def interpolate(before, after, measured_at):
    """同组前后两次归零读数之间按实测时刻线性插值。"""
    start, end = before["read_at"], after["read_at"]
    if end <= start:
        return float(after["tension_zero_n"])
    ratio = (measured_at - start).total_seconds() / (end - start).total_seconds()
    if ratio <= 0:
        return float(before["tension_zero_n"])
    if ratio >= 1:
        return float(after["tension_zero_n"])
    return float(before["tension_zero_n"]) + ratio * (
        float(after["tension_zero_n"]) - float(before["tension_zero_n"]))


def merge_row(row, readings):
    """扣掉拉力零偏后的有效量测；缺失或异常时保留原值并记录原因。"""
    pair = bracket(readings, row["measured_at"])
    if pair is None:
        return {"status": RAW, "effective_tension_n": None, "zero_before_id": None,
                "zero_after_id": None, "reason": "missing_bracketing_zero"}
    before, after = pair
    zero = interpolate(before, after, row["measured_at"])
    effective = float(row["tension_n"]) - zero
    base = {"zero_before_id": before["id"], "zero_after_id": after["id"]}
    if effective <= 0:
        return {"status": INVALID, "effective_tension_n": effective,
                "reason": "effective_tension_nonpositive", **base}
    return {"status": READY, "effective_tension_n": effective, "reason": None, **base}


def candidate_key(row):
    return (round(float(row["pitch_mm"]), PRECISION),
            round(float(row["offset_mm"]), PRECISION),
            round(float(row["effective_tension_n"]), PRECISION),
            row["label"])


def candidate_hash(rows):
    if not rows:
        return None
    payload = [[row["id"], *candidate_key(row)] for row in rows]
    return sha256(dumps(sorted(payload), ensure_ascii=False).encode()).hexdigest()


def _candidates(rows):
    return sorted((row for row in rows if row["status"] == READY), key=lambda row: row["id"])


def plan_needle(rows, decision):
    """判定一根针当前应处的状态，不写库。

    裁定以候选集合的哈希为准：候选有增减或数值变化后哈希不再匹配，
    该针进入重开状态，须由教师按新候选重新选定，期间不出新分数。
    """
    candidates = _candidates(rows)
    digest = candidate_hash(candidates)
    if decision is not None:
        if decision["status"] == "active" and decision["candidate_hash"] == digest:
            selected = next((row for row in candidates if row["id"] == decision["measurement_id"]), None)
            if selected is not None:
                return _plan("decided", candidates, digest, selected, decision)
        return _plan("reopened", candidates, digest, None, decision)
    if not candidates:
        if rows and all(row["status"] == INVALID for row in rows):
            return _plan(INVALID, candidates, digest, None, None)
        if rows and all(row["status"] in {RAW, INVALID} for row in rows):
            return _plan(RAW, candidates, digest, None, None)
        return _plan("no_measurement", candidates, digest, None, None)
    distinct = {}
    for row in candidates:
        distinct.setdefault(candidate_key(row), row)
    if len(distinct) == 1:
        return _plan("determined", candidates, digest, next(iter(distinct.values())), None)
    return _plan("disputed", candidates, digest, None, None)


def _plan(status, candidates, digest, selected, decision):
    return {"status": status, "candidate_hash": digest,
            "selected_measurement_id": selected["id"] if selected else None,
            "selected": selected, "candidates": candidates, "decision": decision}


def _archive(db, felt_code, ordinal, measurement_id, digest, status, actor, reason,
             decided_by=None, decided_at=None):
    db.execute("""INSERT INTO needle_decision_archive
                  (id,felt_code,ordinal,measurement_id,candidate_hash,status,decided_by,
                   decided_at,archived_by,archived_at,reason)
                  VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
               (uuid4().hex, felt_code, ordinal, measurement_id, digest, status,
                decided_by or actor, decided_at or _now(), actor, _now(), reason))


def _decision(db, felt_code, ordinal):
    return db.one("SELECT * FROM needle_decisions WHERE felt_code=%s AND ordinal=%s",
                  (felt_code, ordinal))


def _measurement_rows(db, felt_code, ordinal):
    return db.all("""SELECT m.*, z.status, z.effective_tension_n, z.zero_before_id,
                            z.zero_after_id, z.reason
                     FROM offline_measurements m
                     LEFT JOIN offline_merged_measurements z ON z.measurement_id=m.id
                     WHERE m.felt_code=%s AND m.ordinal=%s
                     ORDER BY m.group_code,m.measured_at,m.id""", (felt_code, ordinal))


def _upsert_merge(db, measurement_id, merged):
    values = (merged["status"], merged["effective_tension_n"], merged["zero_before_id"],
              merged["zero_after_id"], merged["reason"], _now())
    if db.one("SELECT measurement_id FROM offline_merged_measurements WHERE measurement_id=%s",
              (measurement_id,)):
        db.execute("""UPDATE offline_merged_measurements
                      SET status=%s,effective_tension_n=%s,zero_before_id=%s,zero_after_id=%s,
                          reason=%s,computed_at=%s WHERE measurement_id=%s""",
                   (*values, measurement_id))
    else:
        db.execute("""INSERT INTO offline_merged_measurements
                      (status,effective_tension_n,zero_before_id,zero_after_id,reason,computed_at,
                       measurement_id) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (*values, measurement_id))


def _store_score(db, felt_code, ordinal, selected, score):
    if db.one("SELECT ordinal FROM needle_scores WHERE felt_code=%s AND ordinal=%s",
              (felt_code, ordinal)):
        db.execute("""UPDATE needle_scores SET measurement_id=%s,score=%s,disposition=%s,
                      standard_json=%s,computed_at=%s WHERE felt_code=%s AND ordinal=%s""",
                   (selected["id"], score["score"], score["disposition"],
                    dumps(score["standard"]), _now(), felt_code, ordinal))
    else:
        db.execute("""INSERT INTO needle_scores
                      (felt_code,ordinal,measurement_id,score,disposition,standard_json,computed_at)
                      VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                   (felt_code, ordinal, selected["id"], score["score"], score["disposition"],
                    dumps(score["standard"]), _now()))


def _clear_score(db, felt_code, ordinal):
    db.execute("DELETE FROM needle_scores WHERE felt_code=%s AND ordinal=%s",
               (felt_code, ordinal))


def _ordinals(db, felt_code):
    ordinals = {row["ordinal"] for row in db.all(
        "SELECT ordinal FROM offline_measurements WHERE felt_code=%s", (felt_code,))}
    ordinals |= {row["ordinal"] for row in db.all(
        "SELECT ordinal FROM needle_decisions WHERE felt_code=%s", (felt_code,))}
    ordinals |= {row["ordinal"] for row in db.all(
        "SELECT ordinal FROM needle_scores WHERE felt_code=%s", (felt_code,))}
    return sorted(ordinals)


def _model(db, pattern, cache):
    if pattern not in cache:
        try:
            cache[pattern] = Boundary(reference_rows(db, pattern))
        except HTTPException as error:
            cache[pattern] = error.detail
    return cache[pattern]


def _sync_felt(db, strip, actor):
    """重算一块练习毡上所有受影响针的裁定留档、分数与待定状态。"""
    ordinals = _ordinals(db, strip["code"])
    cache = {}
    plans = {}
    for ordinal in ordinals:
        rows = _measurement_rows(db, strip["code"], ordinal)
        plan = plan_needle(rows, _decision(db, strip["code"], ordinal))
        plans[ordinal] = plan
        if plan["status"] in {"decided", "determined"}:
            model = _model(db, strip["pattern"], cache)
            if isinstance(model, str):
                _clear_score(db, strip["code"], ordinal)
                continue
            selected = plan["selected"]
            measurement = {"ordinal": ordinal, "pitch_mm": selected["pitch_mm"],
                           "offset_mm": selected["offset_mm"],
                           "tension_n": selected["effective_tension_n"],
                           "label": selected["label"]}
            score = model.judge(measurement, strip["nominal_mm"])
            _store_score(db, strip["code"], ordinal, selected, score)
        else:
            _clear_score(db, strip["code"], ordinal)
    for ordinal, plan in plans.items():
        decision = plan["decision"]
        if decision is None:
            continue
        if plan["status"] == "decided":
            if decision["status"] != "active":
                db.execute("""UPDATE needle_decisions SET status='active',reopened_at=NULL
                              WHERE felt_code=%s AND ordinal=%s""", (strip["code"], ordinal))
        elif decision["status"] != "reopened":
            _archive(db, strip["code"], ordinal, decision["measurement_id"],
                     decision["candidate_hash"], "reopened", actor, "candidates_changed",
                     decision["decided_by"], decision["decided_at"])
            db.execute("""UPDATE needle_decisions SET status='reopened',reopened_at=%s
                          WHERE felt_code=%s AND ordinal=%s""",
                       (_now(), strip["code"], ordinal))


def _recompute_group(db, group_code):
    readings = db.all("""SELECT * FROM offline_zero_readings WHERE group_code=%s
                         ORDER BY read_at""", (group_code,))
    for row in db.all("""SELECT * FROM offline_measurements WHERE group_code=%s
                         ORDER BY felt_code,ordinal,measured_at,id""", (group_code,)):
        _upsert_merge(db, row["id"], merge_row(row, readings))


def _group_felts(db, group_code):
    return {row["felt_code"] for row in db.all(
        "SELECT DISTINCT felt_code FROM offline_measurements WHERE group_code=%s", (group_code,))}


def _lock_felts(db, codes):
    for code in sorted(codes):
        felt(db, code, lock=True)


def _recompute_and_sync(db, group_code, actor):
    _recompute_group(db, group_code)
    strips = {code: felt(db, code) for code in _group_felts(db, group_code)}
    for strip in strips.values():
        _sync_felt(db, strip, actor)


def _needle_summary(db, strip, ordinal):
    rows = _measurement_rows(db, strip["code"], ordinal)
    decision = _decision(db, strip["code"], ordinal)
    plan = plan_needle(rows, decision)
    score = db.one("SELECT * FROM needle_scores WHERE felt_code=%s AND ordinal=%s",
                   (strip["code"], ordinal))
    archives = db.all("""SELECT * FROM needle_decision_archive WHERE felt_code=%s AND ordinal=%s
                         ORDER BY archived_at""", (strip["code"], ordinal))
    return {
        "ordinal": ordinal, "status": plan["status"],
        "candidate_hash": plan["candidate_hash"],
        "selected_measurement_id": plan["selected_measurement_id"],
        "candidates": [{
            "measurement_id": row["id"], "group_code": row["group_code"],
            "measured_at": row["measured_at"], "pitch_mm": row["pitch_mm"],
            "offset_mm": row["offset_mm"], "tension_n": row["tension_n"],
            "effective_tension_n": row["effective_tension_n"],
            "status": row["status"], "reason": row["reason"],
            "is_candidate": row["status"] == READY,
            "zero_before_id": row["zero_before_id"], "zero_after_id": row["zero_after_id"],
            "label": row["label"], "note": row["note"], "recorded_by": row["recorded_by"],
        } for row in rows],
        "decision": None if decision is None else {
            "measurement_id": decision["measurement_id"], "decided_by": decision["decided_by"],
            "decided_at": decision["decided_at"], "stale": plan["status"] == "reopened",
        },
        "archives": [{
            "measurement_id": row["measurement_id"], "candidate_hash": row["candidate_hash"],
            "status": row["status"], "reason": row["reason"], "decided_by": row["decided_by"],
            "decided_at": row["decided_at"], "archived_at": row["archived_at"],
        } for row in archives],
        "score": None if score is None else {
            "measurement_id": score["measurement_id"], "score": score["score"],
            "disposition": score["disposition"], "standard": loads(score["standard_json"]),
            "computed_at": score["computed_at"],
        },
    }


def _groups(db, felt_code):
    return [row["group_code"] for row in db.all(
        "SELECT DISTINCT group_code FROM offline_measurements WHERE felt_code=%s "
        "UNION SELECT DISTINCT group_code FROM offline_zero_readings ORDER BY group_code",
        (felt_code,))]


def _offline_state(db, strip):
    groups = _groups(db, strip["code"])
    zeros = []
    if groups:
        placeholders = ",".join("%s" for _ in groups)
        zeros = db.all(f"""SELECT * FROM offline_zero_readings WHERE group_code IN ({placeholders})
                           ORDER BY group_code,read_at""", tuple(groups))
    return {
        "felt": strip["code"], "pattern": strip["pattern"],
        "nominal_mm": strip["nominal_mm"],
        "groups": groups,
        "zeros": zeros,
        "needles": [_needle_summary(db, strip, ordinal) for ordinal in _ordinals(db, strip["code"])],
    }


@router.get("/{code}/offline")
def offline_state(code: str, user=Depends(access())):
    with tx() as db:
        return _offline_state(db, felt(db, code))


@router.get("/{code}/offline/zeros")
def offline_zeros(code: str, group_code: str | None = None, user=Depends(access())):
    with tx() as db:
        felt(db, code)
        if group_code:
            return db.all("""SELECT * FROM offline_zero_readings WHERE group_code=%s
                             ORDER BY read_at""", (_group(group_code),))
        return db.all("SELECT * FROM offline_zero_readings ORDER BY group_code,read_at")


@router.post("/{code}/offline/zeros", status_code=201)
def add_zero(code: str, body: ZeroInput, user=Depends(access("operator", "admin"))):
    group_code = _group(body.group_code)
    read_at = _naive(body.read_at)
    with tx() as db:
        felt(db, code)
        _lock_felts(db, _group_felts(db, group_code))
        if db.one("""SELECT id FROM offline_zero_readings
                     WHERE group_code=%s AND read_at=%s""", (group_code, read_at)):
            raise HTTPException(409, "该组在此实测时刻已有归零读数")
        zero_id = uuid4().hex
        db.execute("""INSERT INTO offline_zero_readings
                      (id,group_code,read_at,tension_zero_n,recorded_by)
                      VALUES (%s,%s,%s,%s,%s)""",
                   (zero_id, group_code, read_at, body.tension_zero_n, user["email"]))
        _recompute_and_sync(db, group_code, user["email"])
    return {"zero_id": zero_id}


@router.put("/{code}/offline/zeros/{zero_id}")
def correct_zero(code: str, zero_id: str, body: ZeroPatch,
                 user=Depends(access("operator", "admin"))):
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "没有需要更正的字段")
    with tx() as db:
        felt(db, code)
        row = db.one("SELECT * FROM offline_zero_readings WHERE id=%s", (zero_id,))
        if not row:
            raise HTTPException(404, "找不到归零读数")
        if "read_at" in changes:
            changes["read_at"] = _naive(changes["read_at"])
        _lock_felts(db, _group_felts(db, row["group_code"]))
        conflict = db.one("""SELECT id FROM offline_zero_readings WHERE group_code=%s
                             AND read_at=%s AND id<>%s""",
                          (row["group_code"], changes.get("read_at", row["read_at"]), zero_id))
        if conflict:
            raise HTTPException(409, "该组在此实测时刻已有归零读数")
        assignments = ", ".join(f"{field}=%s" for field in changes)
        db.execute(f"UPDATE offline_zero_readings SET {assignments} WHERE id=%s",
                   (*changes.values(), zero_id))
        _recompute_and_sync(db, row["group_code"], user["email"])
        return db.one("SELECT * FROM offline_zero_readings WHERE id=%s", (zero_id,))


@router.delete("/{code}/offline/zeros/{zero_id}")
def remove_zero(code: str, zero_id: str, user=Depends(access("operator", "admin"))):
    with tx() as db:
        felt(db, code)
        row = db.one("SELECT * FROM offline_zero_readings WHERE id=%s", (zero_id,))
        if not row:
            raise HTTPException(404, "找不到归零读数")
        _lock_felts(db, _group_felts(db, row["group_code"]))
        db.execute("DELETE FROM offline_zero_readings WHERE id=%s", (zero_id,))
        _recompute_and_sync(db, row["group_code"], user["email"])
        return {"deleted": zero_id}


@router.post("/{code}/offline/measurements", status_code=201)
def add_measurement(code: str, body: MeasurementInput, user=Depends(access("operator", "admin"))):
    group_code = _group(body.group_code)
    measured_at = _naive(body.measured_at)
    with tx() as db:
        strip = felt(db, code, lock=True)
        if strip["cohort"] != "exercise":
            raise HTTPException(409, "离线量测只合并练习毡")
        if db.one("""SELECT id FROM offline_measurements
                     WHERE group_code=%s AND felt_code=%s AND ordinal=%s""",
                  (group_code, code, body.ordinal)):
            raise HTTPException(409, "该组已记录此针的量测，请更正原记录")
        measurement_id = uuid4().hex
        db.execute("""INSERT INTO offline_measurements
                      (id,group_code,felt_code,ordinal,pitch_mm,offset_mm,tension_n,measured_at,
                       label,note,recorded_by)
                      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                   (measurement_id, group_code, code, body.ordinal, body.pitch_mm,
                    body.offset_mm, body.tension_n, measured_at, body.label, body.note,
                    user["email"]))
        row = db.one("SELECT * FROM offline_measurements WHERE id=%s", (measurement_id,))
        readings = db.all("""SELECT * FROM offline_zero_readings WHERE group_code=%s
                             ORDER BY read_at""", (group_code,))
        _upsert_merge(db, measurement_id, merge_row(row, readings))
        _sync_felt(db, strip, user["email"])
        return _needle_summary(db, strip, body.ordinal)


@router.put("/{code}/offline/measurements/{measurement_id}")
def correct_measurement(code: str, measurement_id: str, body: MeasurementPatch,
                        user=Depends(access("operator", "admin"))):
    with tx() as db:
        strip = felt(db, code, lock=True)
        row = db.one("SELECT * FROM offline_measurements WHERE id=%s AND felt_code=%s",
                     (measurement_id, code))
        if not row:
            raise HTTPException(404, "找不到该量测记录")
        changes = body.model_dump(exclude_unset=True)
        if not changes:
            raise HTTPException(422, "没有需要更正的字段")
        if "measured_at" in changes:
            changes["measured_at"] = _naive(changes["measured_at"])
        assignments = ", ".join(f"{field}=%s" for field in changes)
        db.execute(f"UPDATE offline_measurements SET {assignments} WHERE id=%s",
                   (*changes.values(), measurement_id))
        row = db.one("SELECT * FROM offline_measurements WHERE id=%s", (measurement_id,))
        readings = db.all("""SELECT * FROM offline_zero_readings WHERE group_code=%s
                             ORDER BY read_at""", (row["group_code"],))
        _upsert_merge(db, measurement_id, merge_row(row, readings))
        _sync_felt(db, strip, user["email"])
        return _needle_summary(db, strip, row["ordinal"])


@router.delete("/{code}/offline/measurements/{measurement_id}")
def remove_measurement(code: str, measurement_id: str, user=Depends(access("operator", "admin"))):
    with tx() as db:
        strip = felt(db, code, lock=True)
        row = db.one("SELECT * FROM offline_measurements WHERE id=%s AND felt_code=%s",
                     (measurement_id, code))
        if not row:
            raise HTTPException(404, "找不到该量测记录")
        db.execute("DELETE FROM offline_merged_measurements WHERE measurement_id=%s",
                   (measurement_id,))
        db.execute("DELETE FROM offline_measurements WHERE id=%s", (measurement_id,))
        _sync_felt(db, strip, user["email"])
        return {"deleted": measurement_id}


@router.post("/{code}/offline/recompute")
def recompute(code: str, user=Depends(access("operator", "admin"))):
    with tx() as db:
        strip = felt(db, code, lock=True)
        group_codes = {row["group_code"] for row in db.all(
            "SELECT DISTINCT group_code FROM offline_measurements WHERE felt_code=%s",
            (code,))}
        for group_code in sorted(group_codes):
            _recompute_group(db, group_code)
        _sync_felt(db, strip, user["email"])
        return _offline_state(db, strip)


@router.post("/{code}/offline/decisions")
def decide(code: str, body: DecisionInput, user=Depends(access("admin"))):
    with tx() as db:
        strip = felt(db, code, lock=True)
        rows = _measurement_rows(db, code, body.ordinal)
        candidates = _candidates(rows)
        digest = candidate_hash(candidates)
        decision = _decision(db, code, body.ordinal)
        plan = plan_needle(rows, decision)
        if digest != body.candidate_hash:
            _archive(db, code, body.ordinal, body.measurement_id, body.candidate_hash,
                     "stale", user["email"], "candidates_changed")
            raise HTTPException(409, "候选量测已更新，按旧量测的裁定只留档，请按最新候选重新选定")
        if plan["status"] not in {"disputed", "reopened"}:
            raise HTTPException(409, "此针当前不需要裁定")
        selected = next((row for row in candidates if row["id"] == body.measurement_id), None)
        if selected is None:
            raise HTTPException(409, "所选量测不在当前有效候选中")
        if decision:
            db.execute("""UPDATE needle_decisions
                          SET measurement_id=%s,candidate_hash=%s,status='active',decided_by=%s,
                              decided_at=%s,reopened_at=NULL
                          WHERE felt_code=%s AND ordinal=%s""",
                       (body.measurement_id, digest, user["email"], _now(), code, body.ordinal))
        else:
            db.execute("""INSERT INTO needle_decisions
                          (felt_code,ordinal,measurement_id,candidate_hash,status,decided_by,decided_at)
                          VALUES (%s,%s,%s,%s,'active',%s,%s)""",
                       (code, body.ordinal, body.measurement_id, digest, user["email"], _now()))
        _sync_felt(db, strip, user["email"])
        return _needle_summary(db, strip, body.ordinal)
