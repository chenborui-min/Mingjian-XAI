import random
import time

import numpy as np

from mingjian.common import DomainError, digest, plain
from mingjian.explain import RawAdapter


def pareto_indices(objectives: np.ndarray) -> list[int]:
    return [
        i
        for i, point in enumerate(objectives)
        if not any(
            np.all(other <= point) and np.any(other < point) for j, other in enumerate(objectives) if i != j
        )
    ]


def validate_candidate(
    candidate, original, mutable, lower, upper, categorical, max_changes, integer_fields=()
) -> list[str]:
    reasons = []
    changed = ~np.isclose(candidate, original, rtol=0, atol=1e-7)
    if not np.isfinite(candidate).all():
        reasons.append("nonfinite")
    if any(changed[i] for i in range(len(candidate)) if i not in mutable):
        reasons.append("locked_field")
    if int(changed.sum()) > max_changes:
        reasons.append("too_many_changes")
    if np.any(candidate < lower - 1e-7) or np.any(candidate > upper + 1e-7):
        reasons.append("outside_permitted_range")
    if any(not float(candidate[i]).is_integer() for i in categorical):
        reasons.append("illegal_category")
    if any(not float(candidate[i]).is_integer() for i in integer_fields):
        reasons.append("noninteger_numeric")
    return reasons


def search(
    bundle,
    values: dict,
    *,
    mode="historical",
    locked=None,
    permitted_ranges=None,
    max_changes=3,
    count=3,
    budget=6000,
    seconds=20,
    margin=0.03,
    seed=17,
    robust=True,
    support=True,
    method="beam",
    progress=None,
    audit_models=None,
    variant="legacy", risk=.1, audit_n=20, sensitivity=False,
):
    started = time.perf_counter()
    if mode == "action":
        return {
            "status": "no_actionable_features",
            "candidates": [],
            "mode": mode,
            "message": "当前数据是历史记录，尚未配置有依据的当前可执行字段。可切换到历史条件对照。",
            "generation_calls": 0,
            "audit_calls": 0,
            "seconds": 0,
        }
    if mode != "historical":
        raise DomainError("invalid_mode", "不支持的反事实模式")
    locked = locked or []
    permitted_ranges = permitted_ranges or {}
    adapter = RawAdapter(bundle)
    original = adapter.encode(bundle.as_frame(values))[0]
    reference = adapter.encode(bundle.reference)
    keys = bundle.features
    fields = {f["key"]: f for f in bundle.fields}
    unknown = (set(locked) | set(permitted_ranges)) - {f["key"] for f in bundle.fields}
    if unknown:
        raise DomainError("unknown_constraint", "约束含未知字段", 422, sorted(unknown))
    mutable = [i for i, key in enumerate(keys) if key not in locked and not fields[key].get("locked", False)]
    if not mutable:
        return {
            "status": "constraint_conflict",
            "candidates": [],
            "message": "所有模型字段均已锁定。",
            "generation_calls": 0,
            "audit_calls": 0,
            "seconds": 0,
        }
    lower, upper = reference.min(axis=0), reference.max(axis=0)
    # Preserve valid original values outside the reference sample's extrema.
    lower, upper = np.minimum(lower, original), np.maximum(upper, original)
    categorical = {i for i, key in enumerate(keys) if key in adapter.categories}
    integer_fields = {i for i, key in enumerate(keys) if fields[key].get("integer")}
    for key, bounds in permitted_ranges.items():
        if key not in keys:
            raise DomainError("immutable_range", "模型排除字段不能设置变化范围", 422)
        if (
            key in adapter.categories
            or len(bounds) != 2
            or not np.isfinite(bounds).all()
            or bounds[0] > bounds[1]
        ):
            raise DomainError("invalid_range", "范围约束仅用于数值字段，且下限不能高于上限", 422)
        i = keys.index(key)
        lower[i], upper[i] = max(lower[i], bounds[0]), min(upper[i], bounds[1])
        if i not in mutable and not lower[i] <= original[i] <= upper[i]:
            raise DomainError("constraint_conflict", "锁定字段与取值范围冲突", 422)
    if np.any(lower > upper):
        raise DomainError("constraint_conflict", "范围约束没有交集", 422)
    if any(np.ceil(lower[i]) > np.floor(upper[i]) for i in integer_fields):
        raise DomainError("constraint_conflict", "整数取值范围内没有可行整数", 422)
    # Search, screening and independent noise must share the same integer
    # domain. Rounding after clipping to fractional bounds could leave it.
    for i in integer_fields:
        lower[i], upper[i] = np.ceil(lower[i]), np.floor(upper[i])
    if int(((original < lower) | (original > upper)).sum()) > max_changes:
        raise DomainError("constraint_conflict", "允许范围要求变化的字段数超过最大变化数", 422)
    medians = np.median(reference, axis=0)
    scales = np.median(abs(reference - medians), axis=0)
    scales = np.where(scales > 1e-6, scales, np.maximum(np.ptp(reference, axis=0) / 4, 1))
    scales[list(categorical)] = 1
    rng = np.random.default_rng(seed)
    initial_p = float(adapter.probability(original[None])[0])
    toward_low = initial_p >= bundle.threshold
    target = bundle.threshold - margin if toward_low else bundle.threshold + margin
    from mingjian.reliable import bounds, race, noise
    adaptive=variant in ("adaptive","fixed","v2")
    domain=(mutable,categorical,scales,lower,upper,integer_fields)
    proof=None
    if variant in ("v2","reach","bounds"):
        proof=bounds(bundle,adapter,original,lower,upper,mutable,max_changes,target,toward_low)
        if proof["decision"]!="unknown" or variant=="bounds":
            return plain(dict(status=proof["decision"],reach=proof,variant=variant,
                original_probability=initial_p,threshold=bundle.threshold,mode=mode,target_boundary=target,
                candidates=[],generation_calls=1,audit_calls=0,selection_trace=[],seconds=time.perf_counter()-started,
                message="目标超出保守输出界限。" if proof["decision"]!="unknown" else "未排除可行解，尚需搜索。"))
    if not 0 < target < 1:
        raise DomainError("invalid_margin", "目标间隔超出概率范围", 422)
    calls, rejected, audit_calls = 1, 0, 0
    rejection_counts = {}
    expansion_budget = int(budget * (0.7 if adaptive else 0.8)) if robust else budget
    expansion_seconds = seconds * (0.7 if adaptive else 0.8) if robust else seconds
    seen = set()
    accepted: dict[tuple, dict] = {}
    timed_out = False

    def success(p):
        return p <= target if toward_low else p >= target

    def distance(matrix):
        difference = np.abs(matrix - original) / scales
        for i in categorical:
            difference[:, i] = ~np.isclose(matrix[:, i], original[i])
        return difference.sum(axis=1)

    def evaluate(rows):
        nonlocal calls, rejected, timed_out
        if time.perf_counter() - started >= expansion_seconds:
            timed_out = True
            return np.empty((0, len(keys))), np.array([])
        # Bulk equivalent of validate_candidate, maintaining generation order.
        if not len(rows):
            return np.empty((0,len(keys))),np.array([])
        data=np.asarray(rows,dtype=float)
        unique=[]
        for i,token in enumerate(np.round(data,7).tolist()):
            key=tuple(token)
            if key not in seen:
                seen.add(key)
                unique.append(i)
        if not unique:return np.empty((0,len(keys))),np.array([])
        data=data[unique]
        changed=~np.isclose(data,original,atol=1e-7,rtol=0)
        masks=dict(nonfinite=~np.isfinite(data).all(1),
            locked_field=changed[:,[i for i in range(len(keys)) if i not in mutable]].any(1),
            too_many_changes=changed.sum(1)>max_changes,
            outside_permitted_range=((data<lower-1e-7)|(data>upper+1e-7)).any(1))
        for label,cols in [('illegal_category',categorical),('noninteger_numeric',integer_fields)]:
            z=data[:,list(cols)]
            masks[label]=(z!=np.rint(z)).any(1)
        for label,mask in masks.items():
            if mask.any():rejection_counts[label]=rejection_counts.get(label,0)+int(mask.sum())
        invalid=np.logical_or.reduce(list(masks.values()))
        rejected+=int(invalid.sum())
        matrix=data[~invalid][:max(0,expansion_budget-calls)]
        if not len(matrix):return np.empty((0,len(keys))),np.array([])
        p = adapter.probability(matrix)
        calls += len(matrix)
        costs = distance(matrix)
        sizes=(~np.isclose(matrix,original,atol=1e-7,rtol=0)).sum(1)
        for row, probability, cost,size in zip(matrix, p, costs,sizes, strict=True):
            if success(probability):
                token = tuple(np.round(row, 7))
                accepted[token] = {
                    "vector": row,
                    "probability": float(probability),
                    "distance": float(cost),
                    "changed": int(size),
                }
        return matrix, p

    if progress:
        progress(0, budget, "检索训练参考与生成多起点")
    n_reference = min(len(reference), max(32, budget // 4))
    reference = reference[:n_reference]
    ref_probability = adapter.probability(reference)
    calls += len(reference)
    target_reference = reference[success(ref_probability)]
    if len(target_reference):
        target_reference = target_reference[np.argsort(distance(target_reference))]
    else:
        target_reference = reference[np.argsort(ref_probability if toward_low else -ref_probability)[:32]]
    seeds = []
    for donor in target_reference[:24]:
        for i in mutable:
            candidate = original.copy()
            candidate[i] = donor[i]
            seeds.append(candidate)
        whole = original.copy()
        whole[mutable] = donor[mutable]
        seeds.append(whole)
    beam, probs = np.empty((0, len(keys))), np.array([])
    if method == "beam":
        beam, probs = evaluate(seeds)
    elif method == "nearest":
        beam, probs = evaluate(
            [
                np.array([original[i] if i not in mutable else row[i] for i in range(len(keys))])
                for row in target_reference
            ]
        )
    choices = {
        i: np.unique(reference[:, i])
        if i in categorical
        else np.unique(np.quantile(reference[:, i], [0.05, 0.2, 0.4, 0.6, 0.8, 0.95]))
        for i in mutable
    }
    for _iteration in range(40 if method == "beam" else 0):
        if time.perf_counter() - started >= expansion_seconds:
            timed_out = True
            break
        if calls >= expansion_budget:
            break
        if progress:
            progress(calls, budget, f"约束感知搜索 · {len(accepted)}个达标候选")
        if len(beam):
            gap = np.maximum(probs - target, 0) if toward_low else np.maximum(target - probs, 0)
            order = np.argsort(gap * 10 + distance(beam) * 0.03)
            parents = [original, *beam[order[:12]]]
        else:
            parents = [original]
        next_rows = []
        for parent in parents:
            for i in rng.permutation(mutable):
                for value in rng.choice(choices[i], min(3, len(choices[i])), replace=False):
                    candidate = parent.copy()
                    candidate[i] = value
                    if fields[keys[i]].get("integer"):
                        candidate[i] = np.rint(candidate[i])
                    next_rows.append(candidate)
            # Business-group operator replaces one month's complete observation.
            if bundle.task == "credit":
                month = int(rng.integers(1, 7))
                group = [f"BILL_AMT{month}", f"PAY_AMT{month}", "PAY_0" if month == 1 else f"PAY_{month}"]
                donor = target_reference[int(rng.integers(len(target_reference)))]
                candidate = parent.copy()
                for key in group:
                    if key in keys and keys.index(key) in mutable:
                        candidate[keys.index(key)] = donor[keys.index(key)]
                next_rows.append(candidate)
        beam, probs = evaluate(next_rows)
        if not len(beam):
            break
    if method.startswith("dice"):
        import dice_ml

        remaining = max(0, expansion_budget - calls)
        df = adapter.decode(reference)
        df["outcome"] = (ref_probability[: len(reference)] >= bundle.threshold).astype(int)
        # DiCE transports categorical values as strings. Restore the original
        # schema before calling the pinned model; never fit another predictor.
        for key in adapter.categories:
            df[key] = df[key].astype(str)

        class Counter:
            classes_ = np.array([0, 1])

            def predict_proba(self, frame):
                nonlocal calls
                if calls + len(frame) > expansion_budget or time.perf_counter() - started > expansion_seconds:
                    raise DomainError("search_budget", "DiCE搜索预算已用尽")
                frame = frame.copy()
                for key, categories in adapter.categories.items():
                    lookup = {str(value): value for value in categories}
                    frame[key] = frame[key].map(lookup)
                p = bundle.probability(frame)
                calls += len(frame)
                # Keep valid candidates already evaluated by this DiCE run.
                # Budget exhaustion must not discard the run's best-so-far.
                matrix = adapter.encode(frame)
                for vector, probability, cost in zip(matrix, p, distance(matrix), strict=True):
                    if success(probability) and not validate_candidate(
                        vector, original, mutable, lower, upper, categorical, max_changes, integer_fields
                    ):
                        accepted[tuple(np.round(vector, 7))] = {
                            "vector": vector.copy(),
                            "probability": float(probability),
                            "distance": float(cost),
                            "changed": int((~np.isclose(vector, original, atol=1e-7, rtol=0)).sum()),
                        }
                # Transport the requested margin boundary to DiCE's 0.5, so
                # every generator solves the same target, including the margin.
                numerator = p * (1 - target)
                adjusted = numerator / (numerator + (1 - p) * target)
                return np.column_stack([1 - adjusted, adjusted])

        continuous = [key for key in keys if key not in adapter.categories]
        data = dice_ml.Data(dataframe=df, continuous_features=continuous, outcome_name="outcome")
        model = dice_ml.Model(model=Counter(), backend="sklearn")
        dice = dice_ml.Dice(data, model, method="genetic" if method == "dice_genetic" else "random")
        numpy_state, python_state = np.random.get_state(), random.getstate()
        np.random.seed(seed)
        random.seed(seed)
        try:
            query = bundle.as_frame(values).copy()
            for key in adapter.categories:
                query[key] = query[key].astype(str)
            options = {"sample_size": min(max(1, remaining // 2), 2000), "random_seed": seed}
            if method == "dice_genetic":
                options = {"maxiterations": 30, "feature_weights": {key: 1.0 for key in keys}}
            result = dice.generate_counterfactuals(
                query,
                total_CFs=count,
                desired_class=0 if toward_low else 1,
                features_to_vary=[keys[i] for i in mutable],
                permitted_range={
                    keys[i]: [float(lower[i]), float(upper[i])] for i in mutable if i not in categorical
                },
                **options,
            )
            generated = result.cf_examples_list[0].final_cfs_df
            if generated is not None:
                for key, categories in adapter.categories.items():
                    generated[key] = generated[key].astype(str).map({str(v): v for v in categories})
                evaluate(adapter.encode(generated[keys]))
        except DomainError as error:
            if error.code != "search_budget":
                raise
            timed_out = timed_out or time.perf_counter() - started > expansion_seconds
        finally:
            np.random.set_state(numpy_state)
            random.setstate(python_state)
    candidates = sorted(accepted.values(), key=lambda row: (row["distance"], row["changed"]))[
        : (24 if adaptive else max(12, count * 4))
    ]
    selection_trace = []
    trace_by_id = {}
    for candidate in candidates:
        candidate_id = digest({"features": keys, "vector": candidate["vector"]})[:20]
        candidate["candidate_id"] = candidate_id
        record = {
            "candidate_id": candidate_id,
            "encoded_vector": candidate["vector"].copy(),
            "probability": candidate["probability"],
            "distance": candidate["distance"],
            "changed": candidate["changed"],
            "selection_status": "awaiting_screening",
            "selected_before_independent_audit": False,
            "post_audit_status": "not_audited",
        }
        selection_trace.append(record)
        trace_by_id[candidate_id] = record
    screening_rng = np.random.default_rng(seed + 190001)
    screened = []
    for candidate in candidates:
        vector = candidate["vector"]
        candidate["support_distance"] = float(
            np.min(np.sqrt(((reference - vector) / scales) ** 2).mean(axis=1))
        )
        candidate["screening_input_validity"] = None
        if adaptive: continue
        if robust:
            if calls + 6 > budget or time.perf_counter() - started >= seconds:
                trace_by_id[candidate["candidate_id"]]["selection_status"] = "screening_budget_exhausted"
                continue
            perturbations = np.tile(vector, (6, 1))
            for i in mutable:
                if i not in categorical:
                    perturbations[:, i] += screening_rng.normal(0, 0.005 * scales[i], 6)
                    perturbations[:, i] = np.clip(perturbations[:, i], lower[i], upper[i])
                    if fields[keys[i]].get("integer"):
                        perturbations[:, i] = np.rint(perturbations[:, i])
            candidate["screening_input_validity"] = float(
                np.mean(success(adapter.probability(perturbations)))
            )
            calls += 6
        trace_by_id[candidate["candidate_id"]].update(
            screening_input_validity=candidate["screening_input_validity"],
            support_distance=candidate["support_distance"],
        )
        screened.append(candidate)
    # Candidate selection sees only the screening scenarios. Independent audit
    # results below must never feed back into the Pareto set or its ranking.
    if adaptive:
        screened,spent=race(candidates,trace_by_id,adapter,success,domain,screening_rng,
                            budget-calls,started+seconds,risk,variant,count)
        calls+=spent
    elif screened:
        objective = np.array(
            [
                [
                    r["distance"],
                    r["changed"],
                    1 - r["screening_input_validity"] if robust else 0,
                    r["support_distance"] if support else 0,
                ]
                for r in screened
            ]
        )
        pareto = set(pareto_indices(objective))
        for i, candidate in enumerate(screened):
            trace_by_id[candidate["candidate_id"]]["selection_status"] = (
                "pareto_eligible" if i in pareto else "pareto_dominated"
            )
        screened = [screened[i] for i in sorted(pareto)]
        screened.sort(key=lambda r: (1 - r["screening_input_validity"] if robust else 0, r["distance"]))
    candidates = screened[:count]
    selected_ids = {candidate["candidate_id"] for candidate in candidates}
    for candidate in screened:
        trace_by_id[candidate["candidate_id"]].update(
            selection_status="selected" if candidate["candidate_id"] in selected_ids else "candidate_limit",
            selected_before_independent_audit=candidate["candidate_id"] in selected_ids,
        )
    generation_seconds = time.perf_counter() - started
    audit_rng = np.random.default_rng(seed + 700001)
    audit_models = audit_models or []
    final = []
    for index, candidate in enumerate(candidates):
        if progress:
            progress(index, max(1, len(candidates)), "冻结候选 · 独立稳定性审计")
        vector = candidate.pop("vector")
        changes = []
        decoded = adapter.decode(vector[None]).iloc[0].to_dict()
        for i, key in enumerate(keys):
            if not np.isclose(vector[i], original[i], atol=1e-7, rtol=0):
                changes.append(
                    {"key": key, "label": fields[key]["label"], "before": values[key], "after": decoded[key]}
                )
        perturbations=noise(vector,audit_n,audit_rng,*domain)
        perturb_p=adapter.probability(perturbations)
        audit_calls+=len(perturbations)
        input_rate=float(np.mean(success(perturb_p)))
        candidate["stress"]={"1":input_rate}
        candidate["first20"]=float(np.mean(success(perturb_p[:20])))
        if sensitivity:
            for scale in (.5,2,5):
                stress=noise(vector,audit_n,np.random.default_rng(seed+900001+index),*domain,scale)
                candidate["stress"][str(scale)]=float(np.mean(success(adapter.probability(stress))))
                audit_calls+=audit_n
        reconstructed = {**values, **decoded}
        model_scores = []
        for other in audit_models:
            score = float(other.probability(other.as_frame(reconstructed))[0])
            boundary = target  # Main version audit freezes the original policy threshold.
            shifted_boundary = other.threshold - margin if toward_low else other.threshold + margin
            model_scores.append(
                {
                    "model_id": other.model_id,
                    "checksum": getattr(other, "artifact_checksum", None),
                    "seed": other.seed,
                    "threshold": bundle.threshold,
                    "refit_policy_threshold": other.threshold,
                    "target_boundary": boundary,
                    "probability": score,
                    "class_valid": bool(
                        score < bundle.threshold if toward_low else score >= bundle.threshold
                    ),
                    "margin_valid": bool(
                        0 < boundary < 1 and (score <= boundary if toward_low else score >= boundary)
                    ),
                    "separate_policy_shift_margin_valid": bool(
                        0 < shifted_boundary < 1
                        and (score <= shifted_boundary if toward_low else score >= shifted_boundary)
                    ),
                }
            )
        audit_calls += len(model_scores) + 1
        confirmed = float(bundle.probability(bundle.as_frame(reconstructed))[0])
        support_distance = float(np.min(np.sqrt(((reference - vector) / scales) ** 2).mean(axis=1)))
        violations = validate_candidate(
            vector, original, mutable, lower, upper, categorical, max_changes, integer_fields
        )
        if violations or not success(confirmed):
            rejected += 1
            reasons = violations or ["frozen_target_recheck_failed"]
            trace_by_id[candidate["candidate_id"]].update(
                post_audit_status="recheck_failed", recheck_reasons=reasons
            )
            for reason in reasons:
                rejection_counts[reason] = rejection_counts.get(reason, 0) + 1
            continue
        trace_by_id[candidate["candidate_id"]]["post_audit_status"] = "returned"
        final.append(
            {
                **candidate,
                "probability": confirmed,
                "values": reconstructed,
                "changes": changes,
                "hard_constraints_pass": True,
                "input_stress_validity": input_rate,
                "input_audit": [
                    {"scenario": j, "probability": float(p), "margin_valid": bool(success(p))}
                    for j, p in enumerate(perturb_p)
                ],
                "model_audit": model_scores,
                "model_update_validity": float(np.mean([r["margin_valid"] for r in model_scores]))
                if model_scores
                else None,
                "support_distance": support_distance,
                "audit_policy": {"n": audit_n, "seed": seed + 700001, "numeric_noise_mad_scale": 0.005},
                "actionability": "historical_comparison_only",
            }
        )
    final = final[:count]
    return plain(
        {
            "variant":variant,"reach":proof,"risk":risk,"accepted_count":len(accepted),
            "status": ("certified" if final[0]["verdict"]=="pass" else "insufficient_evidence")
            if adaptive and final else "insufficient_evidence" if adaptive and accepted else "success"
            if len(final) >= count
            else "partial_success"
            if final
            else "timeout"
            if timed_out
            else "search_exhausted",
            "candidates": final,
            "selection_trace": selection_trace,
            "selection_trace_scope": {
                "margin_valid_generation_candidates": len(accepted),
                "shortlist_count": len(selection_trace),
                "shortlist_limit": (24 if adaptive else max(12, count * 4)),
                "rule": "finite-look simultaneous bounds, distance, count limit, independent audit" if adaptive else "distance/changed shortlist, screening, Pareto, count limit, then independent audit without replacement",
                "features": keys,
                "categorical_codes": adapter.categories,
                "all_shortlisted_candidates_recorded": True,
                "all_generation_proposals_recorded": False,
            },
            "rejection_counts_by_reason": rejection_counts,
            "rejection_count_note": "a rejected proposal may have multiple reasons; duplicate proposals and low-margin predictions are not hard-constraint rejections",
            "mode": mode,
            "method": method,
            "original_probability": initial_p,
            "threshold": bundle.threshold,
            "target_boundary": target,
            "margin": margin,
            "toward_low": toward_low,
            "generation_calls": calls,
            "audit_calls": audit_calls,
            "rejected_candidates": rejected,
            "seconds": time.perf_counter() - started,
            "generation_seconds": generation_seconds,
            "independent_audit_seconds": time.perf_counter() - started - generation_seconds,
            "model_id": bundle.model_id,
            "seed": seed,
            "constraint_version": 2,
            "generation_budget": {
                "calls": budget,
                "seconds": seconds,
                "screening_reserve_fraction": 0.3 if adaptive else 0.2 if robust else 0,
            },
            "locked": locked,
            "permitted_ranges": permitted_ranges,
            "max_changes": max_changes,
            "model_update_audit": "available" if audit_models else "not_available",
            "model_update_audit_note": "independent same-family seed refits; simulated update sensitivity, not future update assurance",
            "message": "独立压力测试是指定条件下的经验结果；历史条件变化不构成当前行动建议。",
        }
    )
