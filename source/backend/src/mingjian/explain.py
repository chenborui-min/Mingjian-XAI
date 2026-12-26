import time

import numpy as np
import pandas as pd
from sklearn.metrics import pairwise_distances

from mingjian.common import DomainError, digest, plain
from mingjian.models import Bundle


class RawAdapter:
    """Numeric transport for original fields, with reversible categorical codes."""

    def __init__(self, bundle: Bundle):
        self.bundle = bundle
        self.fields = {f["key"]: f for f in bundle.fields}
        self.categories = {
            key: self.fields[key]["values"]
            for key in bundle.features
            if self.fields[key]["type"] == "category"
        }

    def encode(self, frame):
        output = frame[self.bundle.features].copy()
        for key, values in self.categories.items():
            mapping = {v: i for i, v in enumerate(values)}
            output[key] = output[key].map(mapping)
        return output.to_numpy(dtype=float)

    def decode(self, matrix):
        result = pd.DataFrame(np.asarray(matrix), columns=self.bundle.features)
        for key, values in self.categories.items():
            indices = np.rint(result[key].to_numpy()).astype(int)
            if ((indices < 0) | (indices >= len(values))).any():
                raise DomainError("explanation_category", "解释采样生成了非法类别")
            result[key] = [values[i] for i in indices]
        return result

    def probability(self, matrix):
        return self.bundle.probability(self.decode(matrix))

    def two_classes(self, matrix):
        p = self.probability(matrix)
        return np.column_stack([1 - p, p])


def probability_shap(bundle, values, seed=17, permutations=5, background_size=32):
    import shap

    adapter = RawAdapter(bundle)
    reference = bundle.reference.sample(min(background_size, len(bundle.reference)), random_state=17)
    background = adapter.encode(reference)
    x = adapter.encode(bundle.as_frame(values))
    explainer = shap.PermutationExplainer(
        adapter.probability, background, feature_names=bundle.features, seed=seed
    )
    result = explainer(x, max_evals=(2 * len(bundle.features) + 1) * permutations, silent=True)
    contributions = np.asarray(result.values)[0]
    base = float(np.asarray(result.base_values).reshape(-1)[0])
    target = float(bundle.probability(bundle.as_frame(values))[0])
    residual = abs(base + contributions.sum() - target)
    if residual > 1e-4:
        raise DomainError("shap_additivity", "概率解释加性检查失败", 409, {"residual": float(residual)})
    fields = {f["key"]: f for f in bundle.fields}
    return plain(
        {
            "method": "Permutation SHAP",
            "output_space": "calibrated_probability",
            "base_value": base,
            "target_value": target,
            "additivity_residual": residual,
            "background_hash": digest(reference.to_dict("records")),
            "seed": seed,
            "permutations": permutations,
            "background_size": len(reference),
            "masking": "interventional replacement of original fields; observed dependence may be broken",
            "contributions": [
                {
                    "key": key,
                    "label": fields[key]["label"],
                    "value": values[key],
                    "contribution": contributions[i],
                }
                for i, key in enumerate(bundle.features)
            ],
        }
    )


def lime_explanation(bundle, values, seed=17, samples=1000):
    from lime.lime_tabular import LimeTabularExplainer

    adapter = RawAdapter(bundle)
    reference = adapter.encode(bundle.reference)
    x = adapter.encode(bundle.as_frame(values))[0]
    cat_indices = [i for i, key in enumerate(bundle.features) if key in adapter.categories]
    cat_names = {
        i: [str(v) for v in adapter.categories[key]]
        for i, key in enumerate(bundle.features)
        if key in adapter.categories
    }
    explainer = LimeTabularExplainer(
        reference,
        feature_names=bundle.features,
        class_names=["negative", "positive"],
        categorical_features=cat_indices,
        categorical_names=cat_names,
        mode="classification",
        random_state=seed,
        discretize_continuous=True,
    )
    result = explainer.explain_instance(
        x, adapter.two_classes, labels=(1,), num_features=len(x), num_samples=samples
    )
    # Independent observed-neighbour evaluation: these rows are never used in
    # LIME's surrogate regression. Its own fit score is reported separately.
    rng = np.random.default_rng(seed + 100003)
    check = reference[rng.choice(len(reference), min(256, len(reference)), replace=False)]
    discrete_check = explainer.discretizer.discretize(check.copy())
    discrete_x = explainer.discretizer.discretize(x.copy())
    binary = (discrete_check == discrete_x).astype(float)
    weights = np.zeros(len(x))
    for index, weight in result.local_exp[1]:
        weights[index] = weight
    predicted = float(result.intercept[1]) + binary @ weights
    actual = adapter.probability(check)
    distances = pairwise_distances(binary, np.ones((1, len(x)))).reshape(-1)
    kernel = np.sqrt(np.exp(-(distances**2) / (0.75 * np.sqrt(len(x))) ** 2))
    weighted_mae = float(np.average(np.abs(actual - predicted), weights=kernel))
    variance = float(np.average((actual - np.average(actual, weights=kernel)) ** 2, weights=kernel))
    r2 = (
        1 - float(np.average((actual - predicted) ** 2, weights=kernel)) / variance
        if variance > 1e-10
        else None
    )
    return plain(
        {
            "method": "LIME",
            "output_space": "local_surrogate_of_calibrated_probability",
            "seed": seed,
            "samples": samples,
            "fit_score": result.score,
            "independent_weighted_mae": weighted_mae,
            "independent_weighted_r2": r2,
            "evaluation_policy": "independent observed reference rows weighted in LIME binary space",
            "evaluation_n": len(check),
            "surrogate_prediction": float(result.local_pred[0]),
            "intercept": float(result.intercept[1]),
            "conditions": [
                {"condition": text, "coefficient": float(weight)} for text, weight in result.as_list(label=1)
            ],
            "coefficients": [
                {"key": bundle.features[i], "coefficient": weight} for i, weight in result.local_exp[1]
            ],
            "comparison_note": "局部条件系数不等于SHAP贡献；两者估计目标有区别",
        }
    )


def native_explanation(bundle: Bundle, values):
    x = bundle.encode(bundle.as_frame(values))
    estimator = bundle.estimator
    names = bundle.preprocessor.get_feature_names_out().tolist()
    if bundle.family == "tree":
        tree = estimator.tree_
        nodes = estimator.decision_path(x).indices
        path = []
        for node in nodes:
            if tree.children_left[node] == tree.children_right[node]:
                path.append(
                    {
                        "node": int(node),
                        "leaf": True,
                        "samples": int(tree.n_node_samples[node]),
                        "class_distribution": plain(tree.value[node].reshape(-1)),
                        "base_probability": float(bundle.base_probability(bundle.as_frame(values))[0]),
                    }
                )
            else:
                feature = tree.feature[node]
                path.append(
                    {
                        "node": int(node),
                        "leaf": False,
                        "feature": names[feature],
                        "observed": float(x[0, feature]),
                        "threshold": float(tree.threshold[node]),
                        "branch": "≤" if x[0, feature] <= tree.threshold[node] else ">",
                        "samples": int(tree.n_node_samples[node]),
                    }
                )
        return {
            "kind": "actual_tree_path",
            "nodes": path,
            "note": "当前样本实际经过的节点；数值为冻结预处理后的字段",
        }
    if bundle.family == "logistic":
        means = bundle.encode(bundle.reference).mean(axis=0)
        contributions = estimator.coef_[0] * (x[0] - means)
        base = float(estimator.intercept_[0] + estimator.coef_[0] @ means)
        target = float(estimator.decision_function(x)[0])
        return plain(
            {
                "kind": "native_additive",
                "output_space": "base_log_odds",
                "base_value": base,
                "target_value": target,
                "additivity_residual": abs(base + contributions.sum() - target),
                "contributions": [
                    {"key": key, "contribution": float(contributions[indices].sum())}
                    for key, indices in bundle.groups.items()
                ],
            }
        )
    if bundle.family == "ebm":
        terms = estimator.eval_terms(x)[0]
        baseline = float(np.asarray(estimator.intercept_).reshape(-1)[0])
        target = float(np.asarray(estimator.decision_function(x)).reshape(-1)[0])
        return plain(
            {
                "kind": "native_additive",
                "output_space": "base_log_odds",
                "base_value": baseline,
                "target_value": target,
                "additivity_residual": abs(baseline + terms.sum() - target),
                "contributions": [
                    {"key": name, "contribution": value}
                    for name, value in zip(estimator.term_names_, terms, strict=True)
                ],
            }
        )
    if bundle.family == "tabnet":
        _, masks = estimator.explain(x)
        steps = [
            {
                "step": int(step) + 1,
                "weights": [float(mask[0, indices].sum()) for indices in bundle.groups.values()],
            }
            for step, mask in masks.items()
        ]
        return {
            "kind": "attention",
            "features": bundle.features,
            "steps": steps,
            "source": "pytorch-tabnet actual forward feature-selection masks",
            "note": "注意力描述本模型的计算行为，忠实度需结合独立扰动诊断",
        }
    return {"kind": "post_hoc_only", "note": "本模型使用后验解释；不生成虚构内部决策路径"}


def tree_shap(bundle, values):
    if bundle.family not in {"tree", "xgboost"}:
        return None
    import shap

    x = bundle.encode(bundle.as_frame(values))
    explainer = shap.TreeExplainer(bundle.estimator, model_output="raw")
    result = explainer(x)
    contributions = np.asarray(result.values)
    baseline = np.asarray(result.base_values)
    if contributions.ndim == 3:
        contributions, base = contributions[0, :, 1], float(baseline[0, 1])
    else:
        contributions, base = contributions[0], float(baseline.reshape(-1)[0])
    target = (
        float(bundle.estimator.predict(x, output_margin=True)[0])
        if bundle.family == "xgboost"
        else float(bundle.estimator.predict_proba(x)[0, 1])
    )
    residual = abs(base + contributions.sum() - target)
    return plain(
        {
            "method": "TreeSHAP",
            "output_space": "base_log_odds" if bundle.family == "xgboost" else "base_probability",
            "base_value": base,
            "target_value": target,
            "additivity_residual": residual,
            "contributions": [
                {"key": key, "contribution": float(contributions[indices].sum())}
                for key, indices in bundle.groups.items()
            ],
            "note": "此图分解基础模型输出，额外概率校准独立进行",
        }
    )


def support_distance(bundle, values):
    encoded = bundle.encode(bundle.as_frame(values))
    ref = bundle.encode(bundle.reference.iloc[:512])
    return float(np.sqrt(((ref - encoded) ** 2).mean(axis=1)).min())


def explain(bundle: Bundle, values: dict, mode="standard", seed=17, progress=None):
    started = time.perf_counter()
    repeats, permutations, samples = (3, 4, 1000) if mode == "standard" else (10, 12, 3000)
    shap_results, lime_results = [], []
    for index in range(repeats):
        if progress:
            progress(index, repeats, f"解释与独立诊断 · 重复 {index + 1}/{repeats}")
        shap_results.append(probability_shap(bundle, values, seed + index, permutations))
        lime_results.append(lime_explanation(bundle, values, seed + index, samples))
    vectors = np.array(
        [[item["contribution"] for item in result["contributions"]] for result in shap_results]
    )
    k = min(5, len(bundle.features))
    top = [set(np.argsort(np.abs(vector))[-k:].tolist()) for vector in vectors]
    stability = [len(top[0] & other) / len(top[0] | other) for other in top[1:]]
    distance = support_distance(bundle, values)
    local_error = float(np.mean([r["independent_weighted_mae"] for r in lime_results]))
    flags = []
    if min(stability, default=1) < 0.5:
        flags.append("explanation_sampling_sensitive")
    if local_error > 0.15:
        flags.append("local_surrogate_error")
    schema = {f["key"]: f for f in bundle.fields}
    outside = [
        key
        for key in bundle.features
        if schema[key]["type"] == "number"
        and not schema[key]["min"] <= float(values[key]) <= schema[key]["max"]
    ]
    if outside:
        flags.append("outside_observed_range")
    return plain(
        {
            "schema_version": 2,
            "model_id": bundle.model_id,
            "task": bundle.task,
            "input_hash": digest(values),
            "target_class": 1,
            "output_space": "calibrated_probability",
            "calibration": "independent sigmoid mapping",
            "mode": mode,
            "probability_shap": shap_results[0],
            "lime": lime_results[0],
            "native": native_explanation(bundle, values),
            "tree_shap": tree_shap(bundle, values),
            "diagnostics": {
                "top_k": k,
                "shap_top_k_jaccard": stability,
                "shap_contribution_std": vectors.std(axis=0),
                "lime_independent_mae_mean": local_error,
                "reference_distance": distance,
                "outside_observed_range": outside,
                "reason_codes": flags,
                "status": "needs_attention" if flags else "checks_completed",
                "rule_status": "heuristic diagnostic thresholds, not calibrated error probabilities",
                "repeats": repeats,
                "seeds": list(range(seed, seed + repeats)),
            },
            "repeated_shap": vectors,
            "seconds": time.perf_counter() - started,
        }
    )


def diagnostic_vector(bundle, values, seed=17, extended=True, reference_bundle=None):
    seed = (seed + int(digest(RawAdapter(bundle).encode(bundle.as_frame(values)))[:8], 16)) % (2**31 - 2)
    p = float(bundle.probability(bundle.as_frame(values))[0])
    entropy = -p * np.log(max(p, 1e-9)) - (1 - p) * np.log(max(1 - p, 1e-9))
    disagreement = (
        abs(p - float(reference_bundle.probability(reference_bundle.as_frame(values))[0]))
        if reference_bundle
        else 0
    )
    basic = [
        p,
        entropy,
        abs(p - bundle.threshold),
        support_distance(bundle, values),
        disagreement,
        int(reference_bundle is not None),
    ]
    if not extended:
        return basic
    a = probability_shap(bundle, values, seed, permutations=2, background_size=16)
    b = probability_shap(bundle, values, seed + 1, permutations=2, background_size=16)
    va = np.array([v["contribution"] for v in a["contributions"]])
    vb = np.array([v["contribution"] for v in b["contributions"]])
    ta, tb = set(np.argsort(abs(va))[-5:]), set(np.argsort(abs(vb))[-5:])
    local = lime_explanation(bundle, values, seed, samples=500)
    return basic + [
        local["independent_weighted_mae"],
        len(ta & tb) / len(ta | tb),
        float(np.mean(abs(va - vb))),
    ]
