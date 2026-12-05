from pathlib import Path
from typing import List,Dict,Tuple
import numpy as np
from PIL import Image

def boxes_in_crop(
    tile_poles: List[Dict], cx0: int, cy0: int, size: int, box_size: int
) -> List[Tuple[float, float, float, float]]:
    """返回裁剪窗口内的 YOLO 归一化标注 (xc, yc, bw, bh)."""
    labels = []
    half = box_size / 2.0
    margin = 16  # 杆心至少距离边缘 16 像素才算有效标注
    for p in tile_poles:
        lx = p["px_x"] - cx0
        ly = p["px_y"] - cy0
        if margin <= lx <= size - margin and margin <= ly <= size - margin:
            x1 = max(0.0, lx - half)
            y1 = max(0.0, ly - half)
            x2 = min(float(size), lx + half)
            y2 = min(float(size), ly + half)
            bw = (x2 - x1) / size
            bh = (y2 - y1) / size
            xc = (x1 + x2) / 2.0 / size
            yc = (y1 + y2) / 2.0 / size
            if bw > 0.02 and bh > 0.02:
                labels.append((xc, yc, bw, bh))
    return labels

def is_valid_background(patch: np.ndarray) -> bool:
    """过滤大片纯黑无数据区域，确保负样本是真实地物背景."""
    non_black_ratio = float(np.mean(np.any(patch > 8, axis=2)))
    return non_black_ratio > 0.75

def save_sample(img_patch: np.ndarray, labels: List[Tuple[float, float, float, float]], img_out: Path, lbl_out: Path) -> None:
    Image.fromarray(img_patch).save(img_out, quality=92)
    with lbl_out.open("w", encoding="utf-8") as f:
        for xc, yc, bw, bh in labels:
            f.write(f"0 {xc:.6f} {yc:.6f} {bw:.6f} {bh:.6f}\n")
