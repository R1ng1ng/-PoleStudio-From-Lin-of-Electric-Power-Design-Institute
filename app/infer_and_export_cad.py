from typing import List,Dict,Tuple
import numpy as np
from scipy.optimize import linear_sum_assignment
GLOBAL_NMS_M=2.8
MATCH_DIST_M=3.0

def global_nms_utm(dets: List[Dict], radius_m: float = GLOBAL_NMS_M) -> List[Dict]:
    """按置信度降序做全局地理坐标去重，消除跨图幅边缘和滑窗重叠产生的重复检测."""
    sorted_dets = sorted(dets, key=lambda d: d["score"], reverse=True)
    kept: List[Dict] = []
    r2 = radius_m ** 2
    for d in sorted_dets:
        if any((d["utm_x"] - k["utm_x"]) ** 2 + (d["utm_y"] - k["utm_y"]) ** 2 < r2 for k in kept):
            continue
        kept.append(d)
    return kept

def match_predictions(
    preds: List[Dict], gts: List[Dict], max_dist_m: float = MATCH_DIST_M
) -> Tuple[List[Tuple[Dict, Dict, float]], List[Dict], List[Dict]]:
    """使用匈牙利最优一对一匹配计算 TP / FP / FN 与定位误差."""
    if not preds or not gts:
        return [], list(preds), list(gts)

    p_xy = np.array([[p["utm_x"], p["utm_y"]] for p in preds], dtype=np.float64)
    g_xy = np.array([[g["utm_x"], g["utm_y"]] for g in gts], dtype=np.float64)
    diff = p_xy[:, None, :] - g_xy[None, :, :]
    dist_mat = np.sqrt(np.sum(diff ** 2, axis=2))

    # 超过阈值设为大惩罚
    BIG = 1e6
    cost = np.where(dist_mat <= max_dist_m, dist_mat, BIG)
    row_ind, col_ind = linear_sum_assignment(cost)

    matched_p = set()
    matched_g = set()
    tps: List[Tuple[Dict, Dict, float]] = []
    for r, c in zip(row_ind, col_ind):
        if dist_mat[r, c] <= max_dist_m:
            matched_p.add(r)
            matched_g.add(c)
            tps.append((preds[r], gts[c], float(dist_mat[r, c])))

    fps = [preds[i] for i in range(len(preds)) if i not in matched_p]
    fns = [gts[j] for j in range(len(gts)) if j not in matched_g]
    return tps, fps, fns

def compute_metrics(tps, fps, fns) -> Dict[str, float]:
    tp = len(tps)
    fp = len(fps)
    fn = len(fns)
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * prec * rec / (prec + rec) if (prec + rec) > 0 else 0.0
    mean_err = float(np.mean([d for _, _, d in tps])) if tps else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": prec,
        "recall": rec,
        "f1": f1,
        "mean_err_m": mean_err,
    }
