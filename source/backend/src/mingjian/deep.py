"""Trainable tabular Transformer with per-business-field tokenization and ReGLU.

This is an independently implemented FT-Transformer variant, not a claim of
bitwise reproduction of the original paper's training recipe.
"""

import copy
import random
from collections.abc import Callable

import numpy as np
import torch
from torch import nn


class ReGLU(nn.Module):
    def forward(self, value):
        left, gate = value.chunk(2, dim=-1)
        return left * torch.relu(gate)


class TransformerBlock(nn.Module):
    def __init__(self, width: int, heads: int, dropout: float):
        super().__init__()
        self.norm1 = nn.LayerNorm(width)
        self.attention = nn.MultiheadAttention(width, heads, dropout=dropout, batch_first=True)
        self.norm2 = nn.LayerNorm(width)
        self.ffn = nn.Sequential(
            nn.Linear(width, width * 4), ReGLU(), nn.Dropout(dropout), nn.Linear(width * 2, width)
        )
        self.dropout = nn.Dropout(dropout)

    def forward(self, value):
        z = self.norm1(value)
        value = value + self.dropout(self.attention(z, z, z, need_weights=False)[0])
        return value + self.dropout(self.ffn(self.norm2(value)))


class TabularTransformer(nn.Module):
    def __init__(self, groups: list[list[int]], width: int = 32, layers: int = 2):
        super().__init__()
        self.groups = groups
        self.tokenizers = nn.ModuleList([nn.Linear(len(group), width) for group in groups])
        self.cls = nn.Parameter(torch.zeros(1, 1, width))
        nn.init.normal_(self.cls, std=0.02)
        self.blocks = nn.Sequential(*[TransformerBlock(width, 4, 0.1) for _ in range(layers)])
        self.head = nn.Sequential(nn.LayerNorm(width), nn.ReLU(), nn.Linear(width, 1))

    def forward(self, value):
        tokens = torch.stack(
            [layer(value[:, group]) for group, layer in zip(self.groups, self.tokenizers, strict=True)], dim=1
        )
        tokens = torch.cat([self.cls.expand(len(value), -1, -1), tokens], dim=1)
        return self.head(self.blocks(tokens)[:, 0]).squeeze(-1)


class FTClassifier:
    def __init__(self, groups: list[list[int]], seed: int, epochs: int = 40, width: int = 32, device="cpu"):
        self.groups, self.seed, self.epochs, self.width = groups, seed, epochs, width
        self.classes_ = np.array([0, 1])
        self.history: list[dict] = []
        self.best_epoch = 0
        self.training_device = device

    def fit(self, x, y, eval_x=None, eval_y=None, callback: Callable | None = None):
        random.seed(self.seed)
        np.random.seed(self.seed)
        torch.manual_seed(self.seed)
        torch.set_num_threads(4)
        device = getattr(self, "training_device", "cpu")
        if device == "cuda":
            torch.cuda.manual_seed_all(self.seed)
            torch.use_deterministic_algorithms(True)
            torch.backends.cudnn.benchmark = False
        self.model = TabularTransformer(self.groups, self.width).to(device)
        optimizer = torch.optim.AdamW(self.model.parameters(), lr=0.001, weight_decay=0.0001)
        loss_fn = nn.BCEWithLogitsLoss()
        data = torch.as_tensor(np.asarray(x), dtype=torch.float32, device=device)
        labels = torch.as_tensor(np.asarray(y), dtype=torch.float32, device=device)
        generator = torch.Generator().manual_seed(self.seed)
        best, stale, weights = float("inf"), 0, None
        for epoch in range(self.epochs):
            self.model.train()
            permutation = torch.randperm(len(data), generator=generator)
            losses = []
            for indices in permutation.split(512):
                optimizer.zero_grad(set_to_none=True)
                loss = loss_fn(self.model(data[indices]), labels[indices])
                loss.backward()
                nn.utils.clip_grad_norm_(self.model.parameters(), 1)
                optimizer.step()
                losses.append(float(loss.detach().cpu()))
            validation = float(np.mean(losses))
            if eval_x is not None:
                from sklearn.metrics import log_loss

                validation = float(log_loss(eval_y, self.predict_proba(eval_x), labels=[0, 1]))
            self.history.append(
                {"epoch": epoch + 1, "train_loss": float(np.mean(losses)), "validation_loss": validation}
            )
            if callback:
                callback(epoch + 1, self.epochs)
            if validation < best - 1e-5:
                best, stale, weights, self.best_epoch = (
                    validation,
                    0,
                    copy.deepcopy(self.model.state_dict()),
                    epoch + 1,
                )
            else:
                stale += 1
            if eval_x is not None and stale >= 7:
                break
        if eval_x is not None and weights is not None:
            self.model.load_state_dict(weights)
        self.model.eval()
        # Never embed CUDA tensors in the immutable serving package.
        self.model.cpu()
        return self

    def predict_proba(self, x):
        self.model.eval()
        output = []
        with torch.inference_mode():
            device = next(self.model.parameters()).device
            for batch in torch.as_tensor(np.asarray(x), dtype=torch.float32, device=device).split(512):
                output.append(torch.sigmoid(self.model(batch)).cpu().numpy())
        p = np.concatenate(output) if output else np.array([], dtype=float)
        return np.column_stack([1 - p, p])
