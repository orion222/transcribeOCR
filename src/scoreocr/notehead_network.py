"""Offline experiment in filled notehead segmentation."""

import argparse
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

RADIUS = 4
WIDTH = 2 * RADIUS + 1


def training_patches(rng, count=4096):
    """Label each patch by whether its center belongs to an ellipse."""
    patches = np.zeros((count, WIDTH, WIDTH), np.float32)
    labels = np.zeros(count, np.float32)
    for i, patch in enumerate(patches):
        if i % 4:
            center = tuple(map(int, rng.integers(-3, WIDTH + 3, 2)))
            axes = (int(rng.integers(5, 8)), int(rng.integers(4, 6)))
            cv2.ellipse(patch, center, axes, -20, 0, 360, 1, -1)
            labels[i] = patch[RADIUS, RADIUS]
        # Staff and stem pixels are distractors, even across a head.
        row, col = rng.integers(0, WIDTH + 3, 2)
        patch[row:row + rng.integers(1, 3), :] = 1
        patch[:, col:col + rng.integers(1, 3)] = 1
    patches *= rng.uniform(0.65, 1, (count, 1, 1))
    patches += rng.normal(0, 0.04, patches.shape)
    return patches.reshape(count, -1), labels


def sigmoid(x):
    return 1 / (1 + np.exp(-np.clip(x, -50, 50)))


def train():
    """Fit eight tanh filters and a sigmoid readout with cross-entropy SGD."""
    rng = np.random.default_rng(42)
    patches, labels = training_patches(rng)
    kernels = rng.normal(0, 0.1, (WIDTH**2, 8)).astype(np.float32)
    biases = np.zeros(8, np.float32)
    weights = rng.normal(0, 0.1, 8).astype(np.float32)
    offset = 0.0
    for _ in range(20):
        for indices in np.split(rng.permutation(len(labels)), 32):
            x = patches[indices]
            hidden = np.tanh(x @ kernels + biases)
            error = (sigmoid(hidden @ weights + offset) - labels[indices]) / len(x)
            gradient = error[:, None] * weights * (1 - hidden**2)
            kernels -= 0.15 * (x.T @ gradient)
            biases -= 0.15 * gradient.sum(axis=0)
            weights -= 0.15 * (hidden.T @ error)
            offset -= 0.15 * error.sum()
    return kernels.T.reshape(-1, WIDTH, WIDTH), biases, weights, offset


def predict(gray, model):
    """Apply the patch network densely without materializing page patches."""
    kernels, biases, weights, offset = model
    ink = 1 - gray.astype(np.float32) / 255
    logits = np.full(ink.shape, offset, np.float32)
    for kernel, bias, weight in zip(kernels, biases, weights, strict=True):
        activation = cv2.filter2D(ink, -1, kernel, borderType=cv2.BORDER_CONSTANT)
        logits += weight * np.tanh(activation + bias)
    return np.rint(255 * sigmoid(logits)).astype(np.uint8)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("page", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.output.suffix.lower() != ".png":
        parser.error("output must be a PNG")
    with Image.open(args.page) as page:
        gray = np.asarray(page.convert("L"))
    mask = predict(gray, train())
    with args.output.open("xb") as stream:
        Image.fromarray(mask).save(stream, format="PNG")


if __name__ == "__main__":
    main()
