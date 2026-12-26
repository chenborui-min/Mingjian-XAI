"""Shared provenance and rendering helpers for the seventeen evidence figures."""

import json
from html import escape
from importlib.metadata import version
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mingjian.common import atomic_bytes, atomic_json, file_hash, now
from mingjian.config import settings
from mingjian.experiments import source_fingerprint
from mingjian.plots import STYLE

COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#555555", "#777722", "#8C564B"]
STYLE = {**STYLE, "svg.hashsalt": "mingjian-evidence-v1", "font.size": 10, "figure.dpi": 120}


class Figures:
    def __init__(self, study_id):
        self.root = settings().root
        self.study_id = study_id
        self.folder = self.root / "artifacts/evidence-figures" / study_id
        (self.folder / "sources").mkdir(parents=True, exist_ok=True)
        self.entries = {f"F{i:02}": {"status": "pending"} for i in range(1, 18)}

    def save(self, code, fig, caption, data, sources=()):
        table = self.folder / "sources" / (code + ".json")
        atomic_json(table, data)
        files = {}
        for extension in ("png", "svg"):
            path = self.folder / (code + "." + extension)
            metadata = {"Date": None} if extension == "svg" else None
            fig.savefig(path, dpi=300, metadata=metadata, facecolor="white")
            files[path.name] = file_hash(path)
        inches = fig.get_size_inches().tolist()
        plt.close(fig)
        references = {p.relative_to(self.root).as_posix(): file_hash(p) for p in map(Path, sources)}
        references[table.relative_to(self.root).as_posix()] = file_hash(table)
        metadata = {
            "figure": code,
            "caption": caption,
            "source_hash": source_fingerprint(),
            "source_files": references,
            "files": files,
            "physical_inches": inches,
            "png_dpi": 300,
            "visual_review": "pending",
            "publication_target": "not specified",
            "transformations": "defined in scripts/figure_development.py or scripts/figure_final.py",
            "renderer_sources": {
                name: file_hash(Path(__file__).parent / name)
                for name in (
                    "figure_common.py",
                    "figure_development.py",
                    "figure_final.py",
                    "export_evidence_figures.py",
                )
            },
            "renderer_versions": {name: version(name) for name in ("matplotlib", "numpy", "pandas")},
        }
        atomic_json(self.folder / (code + ".provenance.json"), metadata)
        self.entries[code] = {"status": "generated_unreviewed", "files": files, "caption": caption}
        print(code, "generated from saved evidence", flush=True)

    def pending(self, codes, reason):
        for code in codes:
            self.entries[code] = {"status": "pending", "reason": reason}

    def finish(self):
        review_path = self.folder / "visual-review.json"
        review = json.loads(review_path.read_text(encoding="utf-8")) if review_path.exists() else {}
        for code, entry in self.entries.items():
            if (
                entry.get("files")
                and review.get(code, {}).get("files") == entry["files"]
                and review[code].get("passed")
            ):
                entry["status"] = "generated_and_visually_reviewed"
        labels = [
            "数据概况与分区",
            "系统与证据流程",
            "模型性能与 PR / ROC",
            "概率校准与分布",
            "SHAP 分布与分组重要性",
            "单案例概率贡献",
            "真实决策树路径",
            "TabNet 逐步掩码",
            "解释误差与重复稳定性",
            "反事实候选筛选",
            "反事实预算与消融",
            "复核容量与错误捕获",
            "案例事件时间线",
            "接口性能与耗时",
            "两数据集配对增益与区间",
            "分组误差与复核",
            "解释预算与实测成本",
        ]
        cards = []
        for index, (code, entry) in enumerate(self.entries.items()):
            if "files" in entry:
                content = f'<a href="{code}.svg"><img loading="lazy" src="{code}.png" alt="{escape(labels[index])}"></a><p>{escape(entry.get("caption", ""))}</p><p><a href="sources/{code}.json">图源数据</a> · <a href="{code}.provenance.json">来源与校验</a></p>'
            else:
                content = '<p class="pending">待完整评估后生成</p>'
            cards.append(f"<article><h2>{code} · {escape(labels[index])}</h2>{content}</article>")
        gallery = (
            '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>明鉴 · 工程证据图表</title><style>body{margin:0;background:#f4f7fa;color:#183c4b;font:15px system-ui,"Microsoft YaHei",sans-serif}main{max-width:1500px;margin:auto;padding:30px}h1{font-size:27px}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(460px,1fr));gap:20px}article{padding:18px;background:white;border:1px solid #dce7ed;border-radius:10px}h2{font-size:17px}img{width:100%;height:auto}a{color:#176b72}.pending{padding:55px;text-align:center;color:#617781}@media(max-width:520px){section{grid-template-columns:1fr}main{padding:14px}}</style><main><h1>明鉴 · 可再生成的工程证据</h1><p>图表、图源数据和校验信息保存在同一目录。报告与 PPT 待项目校验后制作。</p><section>'
            + "".join(cards)
            + "</section></main></html>"
        )
        atomic_bytes(self.folder / "gallery.html", gallery.encode("utf-8"))
        atomic_json(
            self.folder / "index.json",
            {
                "at": now(),
                "study_id": self.study_id,
                "source_hash": source_fingerprint(),
                "figures": self.entries,
                "generated": sum("files" in v for v in self.entries.values()),
                "reviewed": sum(
                    v["status"] == "generated_and_visually_reviewed" for v in self.entries.values()
                ),
                "report_and_slides": "deferred_pending_user_engineering_review",
            },
        )
