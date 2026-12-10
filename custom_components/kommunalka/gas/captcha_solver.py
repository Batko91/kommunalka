"""Распознаватель капчи газового кабинета: маленькая свёрточная сеть, прямой проход на numpy.

Веса — captcha_weights.npz рядом (обучены на ПК; обучение — вне репозитория).
Только numpy и Pillow (в контейнере HA нет onnxruntime/torch). Сеть: 4 × (свёртка 3×3 + ReLU + max 2×2),
полносвязный слой, 6 голов по 36 знаков (длина капчи всегда 6). Без файла весов модуль не работает —
тогда интеграция сразу просит владельца (пуш с капчей), см. autologin.py.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

WEIGHTS = Path(__file__).with_name("captcha_weights.npz")
SIZE = (280, 100)  # капча сервера: ширина × высота
LENGTH = 6


@dataclass(frozen=True)
class Solution:
    text: str
    confidence: tuple[float, ...]
    threshold: float

    @property
    def confident(self) -> bool:
        """Уверен во всех 6 знаках — можно отправлять; иначе берём другую капчу."""
        return min(self.confidence) >= self.threshold


def reduce_image(img: Image.Image) -> np.ndarray:
    """Капча → оттенки серого 140×50 (среднее каждого квадрата 2×2), uint8. Одна и та же на ПК и в HA."""
    gray = img.convert("L")
    if gray.size != SIZE:
        gray = gray.resize(SIZE, Image.BILINEAR)
    return np.asarray(gray.reduce(2), dtype=np.uint8)


def to_input(u8: np.ndarray) -> np.ndarray:
    """uint8 → «чернила» 0..1 (белое 0, чёрное 1), float32."""
    return 1.0 - u8.astype(np.float32) / 255.0


def preprocess(png: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(png)) as img:
        return to_input(reduce_image(img))


def _conv3x3(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Свёртка 3×3 с полем 1 (как torch Conv2d(padding=1)): x (C,H,W), w (O,C,3,3) → (O,H,W)."""
    xp = np.pad(x, ((0, 0), (1, 1), (1, 1)))
    win = np.lib.stride_tricks.sliding_window_view(xp, (3, 3), axis=(1, 2))  # (C,H,W,3,3)
    return np.tensordot(w, win, axes=([1, 2, 3], [0, 3, 4])) + b[:, None, None]


def _pool2(x: np.ndarray) -> np.ndarray:
    """Максимум по 2×2, остаток отбрасывается (как torch MaxPool2d(2))."""
    c, h, w = x.shape
    h2, w2 = h // 2, w // 2
    return x[:, : h2 * 2, : w2 * 2].reshape(c, h2, 2, w2, 2).max(axis=(2, 4))


class CaptchaSolver:
    def __init__(self, path: Path = WEIGHTS) -> None:
        with np.load(path, allow_pickle=False) as z:
            self.convs: list[tuple[np.ndarray, np.ndarray]] = []
            i = 0
            while f"c{i}_w" in z:
                self.convs.append((z[f"c{i}_w"].astype(np.float32), z[f"c{i}_b"].astype(np.float32)))
                i += 1
            self.fc_w = z["fc_w"].astype(np.float32)
            self.fc_b = z["fc_b"].astype(np.float32)
            self.head_w = z["head_w"].astype(np.float32)
            self.head_b = z["head_b"].astype(np.float32)
            self.alphabet = str(z["alphabet"])
            self.threshold = float(z["threshold"])
            self.version = str(z["version"])

    def logits(self, x: np.ndarray) -> np.ndarray:
        """x: (50,140) «чернила» → (6, 36) логиты."""
        h = x[None].astype(np.float32)
        for w, b in self.convs:
            h = _pool2(np.maximum(_conv3x3(h, w, b), 0.0))
        h = np.maximum(self.fc_w @ h.reshape(-1) + self.fc_b, 0.0)
        return (self.head_w @ h + self.head_b).reshape(LENGTH, -1)

    def solve(self, png: bytes) -> Solution:
        z = self.logits(preprocess(png))
        z = z - z.max(axis=1, keepdims=True)
        p = np.exp(z)
        p /= p.sum(axis=1, keepdims=True)
        idx = p.argmax(axis=1)
        return Solution(
            text="".join(self.alphabet[i] for i in idx),
            confidence=tuple(float(p[k, i]) for k, i in enumerate(idx)),
            threshold=self.threshold,
        )
