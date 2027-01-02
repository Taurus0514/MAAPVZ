# -*- coding: utf-8 -*-
"""禅境花园植物外观粗筛：按图像相似度挑出「疑似重复」的种植位。

只做召回，不做最终判定：同形异色（寒冰菇 / 烈焰菇）可能被聚到同组，
最终是否卖出仍由卖出弹窗 OCR 的植物名精确决定。

禅境花园同一植物可能种在左右架子上呈水平镜像，因此结构相似度取
「同向 / 左右镜像」两者最大值（颜色直方图对镜像不变）。
"""
import cv2
import numpy as np

# 相对花盆中心 (x, y) 的植物主体裁剪，避开右上方水滴气泡与底栏。
_CROP = (-32, -54, 64, 54)


def crop_plant(image, x, y):
    if image is None:
        return None
    h, w = image.shape[:2]
    x0, y0 = max(0, int(x) + _CROP[0]), max(0, int(y) + _CROP[1])
    x1, y1 = min(w, int(x) + _CROP[0] + _CROP[2]), min(h, int(y) + _CROP[1] + _CROP[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return cv2.resize(image[y0:y1, x0:x1], (32, 32), interpolation=cv2.INTER_AREA)


def signature(crop):
    """颜色直方图 + 中心结构向量及其左右镜像向量。"""
    if crop is None:
        return None
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 2], [0, 180, 0, 256, 0, 256])
    cv2.normalize(hist, hist)
    gray = cv2.cvtColor(cv2.resize(crop, (16, 16)), cv2.COLOR_BGR2GRAY).astype(np.float32)
    gray -= gray.mean()
    norm = float(np.linalg.norm(gray))
    struct = gray / norm if norm > 1e-6 else gray
    flat = struct.flatten()
    mirror = np.fliplr(struct).flatten()
    return hist.flatten().astype(np.float32), flat, mirror


def similarity(a, b):
    """同向与左右镜像取较大值，避免左右架子上的同株植物被判为不同。"""
    ha, sa, ma = a
    hb, sb, mb = b
    color = float(np.dot(ha, hb) / (np.linalg.norm(ha) * np.linalg.norm(hb) + 1e-6))
    shape = max(0.0, float(np.dot(sa, sb)), float(np.dot(sa, mb)),
                float(np.dot(ma, sb)), float(np.dot(ma, mb)))
    return 0.65 * color + 0.35 * shape


def candidate_groups(slots, page_image, threshold=0.78):
    """返回 [(slot_index, ...), ...]，仅包含成员数 >= 2 的疑似重复组。"""
    if page_image is None:
        return [list(range(len(slots)))]
    sigs = [signature(crop_plant(page_image, x, y)) for x, y in slots]
    valid = [i for i, s in enumerate(sigs) if s is not None]
    groups = []
    used = set()
    for i in valid:
        if i in used:
            continue
        group = [i]
        used.add(i)
        for j in valid:
            if j in used or j <= i:
                continue
            if similarity(sigs[i], sigs[j]) >= threshold:
                group.append(j)
                used.add(j)
        if len(group) >= 2:
            groups.append(group)
    return groups
