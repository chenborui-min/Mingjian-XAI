"""Regenerate the design's F01-F17 figures with data and file provenance."""

import argparse

from figure_common import Figures
from figure_development import (
    architecture_figure,
    budget_figure,
    case_figures,
    dataset_figure,
    performance_figure,
)
from figure_final import final_figures
from mingjian.study import read_config


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    config = read_config()
    writer = Figures(config["study_id"])
    dataset_figure(writer)
    architecture_figure(writer)
    case_figures(writer)
    budget_figure(writer, config)
    performance_figure(writer)
    final_figures(writer)
    writer.finish()
    if args.require_complete and any("files" not in v for v in writer.entries.values()):
        raise RuntimeError("Some F01-F17 inputs are pending; see the truthful figure index")
    print("Figure index:", writer.folder / "index.json", flush=True)


if __name__ == "__main__":
    main()
