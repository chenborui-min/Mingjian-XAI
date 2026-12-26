import { Button, Descriptions, Table, Tag, App } from "antd";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Chart, palette } from "./chart";
import { Panel } from "./components";
import { api, post, pct, short } from "./api";
import type { Experiment, Scores } from "./types";

type Point = {
  method: string;
  review_fraction: number;
  error_capture: number | null;
};
const methodName: Record<string, string> = {
  B0_random: "随机",
  B1_entropy: "概率熵",
  B2_threshold_distance: "阈值距离",
  B3_no_explanation: "同容量基础排序",
  B4_random_features: "随机特征对照",
  B5_explanation_enhanced: "解释增强排序",
};

export function ExperimentResults({ record }: { record: Experiment }) {
  const details = useQuery({
    queryKey: ["experiment-detail", record.id],
    queryFn: () => api<Experiment>("/experiments/" + record.id),
    enabled: record.kind === "attention" && record.status === "completed",
  });
  const data = details.data?.summary || record.summary;
  if (record.status !== "completed")
    return <p>本次运行未完成，失败状态与产物保留供诊断。</p>;
  if (record.kind === "review") {
    const points = (data.operating_points || []) as Point[];
    const methods = Object.keys(methodName);
    const comparison = data.paired_comparison as {
      difference_b5_minus_b3_at_q20: number | null;
      bootstrap_percentile_95: number[] | null;
    };
    return (
      <>
        <Descriptions
          size="small"
          column={3}
          items={[
            {
              key: "train",
              label: "排序训练",
              children: `${data.n_train} / D_rank`,
            },
            {
              key: "evaluation",
              label: "评估",
              children: `${data.n_evaluation} / ${data.split}`,
            },
            {
              key: "fail",
              label: "解释失败",
              children: String(data.diagnostic_failures),
            },
            {
              key: "difference",
              label: "20%容量差值",
              children:
                comparison?.difference_b5_minus_b3_at_q20 == null
                  ? "未定义"
                  : pct(comparison.difference_b5_minus_b3_at_q20),
            },
            {
              key: "interval",
              label: "配对区间",
              children:
                comparison?.bootstrap_percentile_95
                  ?.map((v) => pct(v))
                  .join(" ~ ") || "未定义",
            },
          ]}
        />
        <Chart
          label="相同复核容量下错误捕获率对照"
          height={330}
          option={{
            color: palette,
            tooltip: { trigger: "axis" },
            legend: { bottom: 0, textStyle: { fontSize: 11 } },
            grid: { left: 65, right: 25, top: 35, bottom: 80 },
            xAxis: { type: "value", name: "复核比例", min: 0, max: 0.5 },
            yAxis: { type: "value", name: "错误捕获率", min: 0, max: 1 },
            series: methods.map((method) => ({
              name: methodName[method],
              type: "line",
              connectNulls: false,
              lineStyle: { width: method.startsWith("B5") ? 3 : 1.5 },
              data: points
                .filter((p) => p.method === method)
                .map((p) => [p.review_fraction, p.error_capture]),
            })),
          }}
        />
        <p className="muted tiny">
          区间为本次运行的配对自助法结果；开发分区结果用于验证，不能作为最终泛化结论。
        </p>
      </>
    );
  }
  if (record.kind === "counterfactual") {
    const summaries = data.summaries as Array<{
      method: string;
      attempted: number;
      coverage: number;
      mean_independent_stress_validity?: number | null;
      mean_model_update_validity?: number | null;
      mean_calls?: number | null;
      mean_seconds?: number | null;
    }>;
    return (
      <Table
        rowKey="method"
        size="small"
        pagination={false}
        scroll={{ x: 850 }}
        dataSource={summaries}
        columns={[
          { title: "方法", dataIndex: "method" },
          { title: "全部尝试数", dataIndex: "attempted" },
          {
            title: "至少一候选覆盖率",
            dataIndex: "coverage",
            render: (v: number) => pct(v),
          },
          {
            title: "输入压力有效率",
            dataIndex: "mean_independent_stress_validity",
            render: (v: number | null) => (v == null ? "—" : pct(v)),
          },
          {
            title: "独立版本有效率",
            dataIndex: "mean_model_update_validity",
            render: (v: number | null) => (v == null ? "—" : pct(v)),
          },
          {
            title: "平均生成调用",
            dataIndex: "mean_calls",
            render: (v: number | null) => (v == null ? "—" : v.toFixed(0)),
          },
          {
            title: "平均总秒数",
            dataIndex: "mean_seconds",
            render: (v: number | null) => (v == null ? "—" : v.toFixed(2)),
          },
        ]}
      />
    );
  }
  if (record.kind === "attention") {
    type Perturbation = {
      method: string;
      replaced_fields: number;
      mean_absolute_probability_change: number;
    };
    const rows = (data.rows || []) as Perturbation[];
    const methods = ["attention", "shap", "random"];
    const labels: Record<string, string> = {
      attention: "TabNet注意力",
      shap: "概率SHAP",
      random: "随机字段",
    };
    const sizes = [...new Set(rows.map((r) => r.replaced_fields))].sort(
      (a, b) => a - b,
    );
    return (
      <>
        <Chart
          label="注意力、SHAP与随机字段的独立替换诊断"
          height={320}
          option={{
            color: palette,
            tooltip: { trigger: "axis" },
            legend: { bottom: 0 },
            grid: { left: 70, right: 30, bottom: 65 },
            xAxis: { type: "category", name: "替换字段数", data: sizes },
            yAxis: { type: "value", name: "平均绝对概率变化", min: 0 },
            series: methods.map((method) => ({
              name: labels[method],
              type: "line",
              data: sizes.map((k) => {
                const selected = rows.filter(
                  (r) => r.method === method && r.replaced_fields === k,
                );
                return selected.length
                  ? selected.reduce(
                      (s, r) => s + r.mean_absolute_probability_change,
                      0,
                    ) / selected.length
                  : null;
              }),
            })),
          }}
        />
        <p className="muted tiny">
          使用训练参考记录中的实际观测值替换字段。该图反映模型对替换的敏感程度，不能单独证明注意力忠实或现实因果关系。
        </p>
      </>
    );
  }
  if (record.kind === "final_evaluation") {
    const scores = data.metrics as Scores;
    const base = data.base_metrics as Scores;
    const intervals = data.metric_intervals as
      { percentile_95?: Record<string, number[]> } | undefined;
    type Group = {
      field: string;
      value: string;
      n: number;
      positive: number;
      negative: number;
      error_rate: number | null;
      error_rate_interval_95: number[] | null;
    };
    const groups = (data.groups || []) as Group[];
    return (
      <>
        <Descriptions
          size="small"
          column={3}
          items={[
            {
              key: "n",
              label: "完整测试集",
              children: scores.n.toLocaleString(),
            },
            {
              key: "ap",
              label: "平均精确率 AP",
              children: scores.average_precision.toFixed(4),
            },
            {
              key: "auc",
              label: "ROC-AUC",
              children: scores.roc_auc?.toFixed(4) ?? "未定义",
            },
            {
              key: "interval",
              label: "AP条件区间",
              children:
                intervals?.percentile_95?.average_precision
                  ?.map((v) => v.toFixed(4))
                  .join(" ~ ") || "未计算",
            },
            {
              key: "prior",
              label: "测试正类比例",
              children: pct(scores.positive_rate),
            },
            {
              key: "tau",
              label: "冻结分类阈值",
              children: pct(scores.threshold),
            },
            {
              key: "raw",
              label: "校准前 AP / Brier",
              children: `${base.average_precision.toFixed(4)} / ${base.brier.toFixed(4)}`,
            },
            {
              key: "cal",
              label: "校准后 AP / Brier",
              children: `${scores.average_precision.toFixed(4)} / ${scores.brier.toFixed(4)}`,
            },
          ]}
        />
        <Chart
          label="完整最终测试的精确率召回率曲线"
          height={300}
          option={{
            color: palette,
            tooltip: { trigger: "axis" },
            grid: { left: 65, right: 35, top: 35, bottom: 50 },
            xAxis: { type: "value", name: "召回率", min: 0, max: 1 },
            yAxis: { type: "value", name: "精确率", min: 0, max: 1 },
            series: [
              {
                type: "line",
                showSymbol: false,
                data: scores.pr_curve.recall.map((r, i) => [
                  r,
                  scores.pr_curve.precision[i],
                ]),
                markLine: {
                  symbol: "none",
                  data: [{ yAxis: scores.positive_rate, name: "正类比例" }],
                },
              },
            ],
          }}
        />
        <Chart
          label="完整最终测试的概率校准曲线"
          height={300}
          option={{
            color: palette,
            tooltip: { trigger: "axis" },
            grid: { left: 65, right: 35, top: 35, bottom: 50 },
            xAxis: { type: "value", name: "平均预测概率", min: 0, max: 1 },
            yAxis: { type: "value", name: "实际正类比例", min: 0, max: 1 },
            series: [
              {
                type: "line",
                connectNulls: false,
                data: scores.calibration.map((b) => [b.prediction, b.observed]),
              },
              {
                type: "line",
                symbol: "none",
                lineStyle: { type: "dashed", color: "#7c898e" },
                data: [
                  [0, 0],
                  [1, 1],
                ],
              },
            ],
          }}
        />
        <Table<Group>
          rowKey={(g) => g.field + ":" + g.value}
          size="small"
          scroll={{ x: 700 }}
          dataSource={groups}
          pagination={{ pageSize: 8 }}
          columns={[
            { title: "分组", render: (_, g) => `${g.field}: ${g.value}` },
            {
              title: "样本 / 正类 / 负类",
              render: (_, g) => `${g.n} / ${g.positive} / ${g.negative}`,
            },
            {
              title: "错误率",
              dataIndex: "error_rate",
              render: (v: number | null) => (v == null ? "—" : pct(v)),
            },
            {
              title: "95%区间",
              render: (_, g) =>
                g.error_rate_interval_95?.map((v) => pct(v)).join(" ~ ") ||
                "样本不足",
            },
          ]}
        />
        <p className="muted tiny">
          区间以本次冻结模型为条件；跨训练种子的变化单独统计。分组结果仅作描述性诊断，不构成公平性认证。
        </p>
      </>
    );
  }
  if (record.kind === "explanation") {
    const values = (data.mean_absolute_shap || []) as Array<{
      key: string;
      value: number;
    }>;
    const ordered = [...values].sort((a, b) => a.value - b.value).slice(-10);
    return (
      <>
        <Descriptions
          size="small"
          column={3}
          items={[
            {
              key: "n",
              label: "成功 / 全部尝试",
              children: `${data.succeeded} / ${data.attempted}`,
            },
            {
              key: "mae",
              label: "独立LIME误差",
              children: Number(data.mean_lime_mae).toFixed(4),
            },
            {
              key: "jaccard",
              label: "平均Top5稳定性",
              children: Number(data.mean_top5_jaccard).toFixed(3),
            },
          ]}
        />
        <Chart
          label="实际解释审计样本的全局SHAP贡献"
          height={330}
          option={{
            grid: { left: 120, right: 40, top: 20, bottom: 40 },
            tooltip: { trigger: "axis" },
            xAxis: { type: "value", name: "平均绝对概率贡献", min: 0 },
            yAxis: { type: "category", data: ordered.map((v) => v.key) },
            series: [
              {
                type: "bar",
                data: ordered.map((v) => v.value),
                itemStyle: { color: "#267c75" },
                barWidth: 17,
              },
            ],
          }}
        />
      </>
    );
  }
  return null;
}

interface Policy {
  id: string;
  model_id: string;
  experiment_id: string;
  state: string;
  checksum: string;
  active: boolean;
  manifest: {
    full_development_validation: boolean;
    n_train: number;
    n_evaluation: number;
    threshold: number;
  };
}
export function ReviewPolicies({
  modelIds,
  canPublish,
}: {
  modelIds: string[];
  canPublish: boolean;
}) {
  const query = useQuery({
    queryKey: ["policies"],
    queryFn: () => api<Policy[]>("/policies"),
  });
  const qc = useQueryClient(),
    { message } = App.useApp();
  async function publish(id: string) {
    try {
      await post("/policies/" + id + "/publish", {});
      await qc.invalidateQueries({ queryKey: ["policies"] });
      message.success("复核策略已发布，新解释将绑定并使用该策略");
    } catch (error) {
      message.error((error as Error).message);
    }
  }
  return (
    <Panel
      title="可发布的复核策略"
      subtitle="只有覆盖全部 D_rank 与 D_gate 的开发验证策略才具备发布条件"
    >
      <Table
        rowKey="id"
        size="small"
        loading={query.isPending}
        dataSource={query.data?.filter((p) => modelIds.includes(p.model_id))}
        pagination={{ pageSize: 5 }}
        scroll={{ x: 700 }}
        columns={[
          {
            title: "策略 / 关联模型",
            render: (_: unknown, p: Policy) => (
              <span>
                <b>{short(p.id)}</b>
                <small className="block muted">模型 {short(p.model_id)}</small>
              </span>
            ),
          },
          {
            title: "训练 / 验证数",
            render: (_: unknown, p: Policy) =>
              `${p.manifest.n_train} / ${p.manifest.n_evaluation}`,
          },
          {
            title: "验证范围",
            render: (_: unknown, p: Policy) => (
              <Tag
                color={
                  p.manifest.full_development_validation ? "cyan" : "default"
                }
              >
                {p.manifest.full_development_validation
                  ? "完整开发分区"
                  : "小样本检查"}
              </Tag>
            ),
          },
          {
            title: "状态",
            render: (_: unknown, p: Policy) =>
              p.active ? <Tag color="green">使用中</Tag> : "候选策略",
          },
          {
            title: "操作",
            render: (_: unknown, p: Policy) => (
              <Button
                size="small"
                disabled={
                  !canPublish ||
                  !p.manifest.full_development_validation ||
                  p.active
                }
                onClick={() => void publish(p.id)}
              >
                发布策略
              </Button>
            ),
          },
        ]}
      />
      <p className="muted tiny">
        分数表示相对复核顺序。发布后重新生成案例解释即可获得评分；复核中心可按优先级排序。
      </p>
    </Panel>
  );
}
