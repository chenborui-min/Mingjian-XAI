import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import {
  Alert,
  App,
  Button,
  Descriptions,
  Drawer,
  Input,
  InputNumber,
  Select,
  Space,
  Table,
  Tabs,
  Tag,
} from "antd";
import {
  ArrowRight,
  Download,
  FileCheck,
  GitBranch,
  Play,
  Plus,
  ScanLine,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api, date, pct, post, short } from "../api";
import { Chart } from "../chart";
import {
  ErrorView,
  Fingerprint,
  JobProgress,
  Loading,
  NoData,
  PageTitle,
  Panel,
  StateTag,
} from "../components";
import { useWorkspace } from "../workbench";
import type {
  Case,
  CaseDetail,
  Dataset,
  Evidence,
  Explanation,
  Field,
  Job,
  Prediction,
} from "../types";

export function useCaseWorkspace() {
  const { datasetId, selectDataset } = useWorkspace(),
    [params, setParams] = useSearchParams();
  const cases = useQuery({
    queryKey: ["cases"],
    queryFn: () => api<Case[]>("/cases"),
  });
  const wanted = cases.data?.find((c) => c.id === params.get("case"));
  useEffect(() => {
    if (wanted && wanted.dataset_id !== datasetId)
      selectDataset(wanted.dataset_id);
  }, [wanted?.id, wanted?.dataset_id]);
  const filtered = (cases.data || []).filter((c) => c.dataset_id === datasetId);
  const caseId = wanted?.id || filtered[0]?.id || "";
  const detail = useQuery({
    queryKey: ["case", caseId],
    queryFn: () => api<CaseDetail>("/cases/" + caseId),
    enabled: !!caseId,
  });
  function choose(id: string) {
    setParams({ case: id });
  }
  return {
    cases: filtered,
    caseId,
    detail,
    choose,
    casesLoading: cases.isPending,
  };
}

export function CasePicker({
  cases,
  value,
  onChange,
}: {
  cases: Case[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <Select
      aria-label="选择分析案例"
      showSearch
      optionFilterProp="label"
      style={{ minWidth: 280, maxWidth: "100%" }}
      placeholder="选择案例"
      value={value || undefined}
      onChange={onChange}
      options={cases.map((c) => ({ value: c.id, label: c.title }))}
    />
  );
}

export function NewCaseDrawer({
  open,
  onClose,
  onCreated,
}: {
  open: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
}) {
  const { dataset } = useWorkspace(),
    qc = useQueryClient(),
    { message } = App.useApp();
  const records = useQuery({
    queryKey: ["case-samples", dataset?.id],
    queryFn: () =>
      api<{ items: Array<Record<string, string | number>> }>(
        `/datasets/${dataset!.id}/records?limit=50`,
      ),
    enabled: !!dataset && open,
  });
  const [values, setValues] = useState<Record<string, string | number>>({}),
    [original, setOriginal] = useState<Record<string, string | number>>({}),
    [row, setRow] = useState<number | null>(null),
    [title, setTitle] = useState(""),
    [busy, setBusy] = useState(false);
  function applyRecord(record: Record<string, string | number>) {
    const { row_id, ...fields } = record;
    setValues(fields);
    setOriginal(fields);
    setRow(Number(row_id));
    setTitle((previous) => previous || "风险复核 · 记录 #" + row_id);
  }
  useEffect(() => {
    if (!open) {
      setTitle("");
      setValues({});
    } else if (records.data?.items.length) applyRecord(records.data.items[0]);
  }, [records.data, open]);
  async function create() {
    if (!dataset) return;
    setBusy(true);
    try {
      const created = await post<Case>("/cases", {
        dataset_id: dataset.id,
        title: title.trim() || "新分析案例",
        values,
        source_row:
          JSON.stringify(values) === JSON.stringify(original) ? row : null,
      });
      await qc.invalidateQueries({ queryKey: ["cases"] });
      await qc.invalidateQueries({ queryKey: ["overview"] });
      onCreated(created.id);
      onClose();
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Drawer
      title="新建分析案例"
      open={open}
      onClose={onClose}
      width={860}
      extra={
        <Button
          type="primary"
          loading={busy}
          disabled={!Object.keys(values).length}
          onClick={() => void create()}
        >
          保存并进入分析 <ArrowRight size={15} />
        </Button>
      }
    >
      <p className="muted">
        选择开发留出记录作为起点，或修改其中的业务字段。改动后的输入会保存为新的独立案例。
      </p>
      {!dataset ? (
        <NoData title="请先准备数据" description="前往数据中心登记官方数据。" />
      ) : records.error ? (
        <ErrorView error={records.error} />
      ) : (
        <>
          <div className="form-row">
            <label>来源记录</label>
            <Select
              style={{ width: "100%" }}
              value={row}
              loading={records.isPending}
              onChange={(id) => {
                const record = records.data?.items.find((r) => r.row_id === id);
                if (record) applyRecord(record);
              }}
              options={records.data?.items.map((r) => ({
                value: r.row_id,
                label: "D_gate · 记录 #" + r.row_id,
              }))}
            />
          </div>
          <div className="form-row">
            <label htmlFor="case-title">案例名称</label>
            <Input
              id="case-title"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={160}
            />
          </div>
          <div className="field-grid">
            {dataset.fields.map((field) => (
              <FieldEditor
                key={field.key}
                field={field}
                value={values[field.key]}
                onChange={(v) => setValues({ ...values, [field.key]: v })}
              />
            ))}
          </div>
          <Alert
            type="info"
            showIcon
            message="这是历史条件对照输入"
            description="修改过去记录用于理解模型，不代表现在执行这些变化能够获得相同的真实结果。"
          />
        </>
      )}
    </Drawer>
  );
}

export function FieldEditor({
  field,
  value,
  onChange,
  disabled = false,
}: {
  field: Field;
  value: string | number | undefined;
  onChange: (v: string | number) => void;
  disabled?: boolean;
}) {
  return (
    <div className="field-editor">
      <label>
        {field.label}
        {field.unit && <small>{field.unit}</small>}
      </label>
      {field.type === "category" ? (
        <Select
          disabled={disabled}
          aria-label={field.label}
          style={{ width: "100%" }}
          value={value}
          options={field.values?.map((v) => ({ value: v, label: String(v) }))}
          onChange={onChange}
        />
      ) : (
        <InputNumber
          disabled={disabled}
          aria-label={field.label}
          style={{ width: "100%" }}
          value={typeof value === "number" ? value : null}
          precision={field.integer ? 0 : 3}
          onChange={(v) => {
            if (v !== null) onChange(Number(v));
          }}
        />
      )}
      <small>
        {field.key}
        {!field.in_model ? " · 审计字段" : ""}
      </small>
    </div>
  );
}

export function Attribution({ result }: { result: Explanation }) {
  const data = [...result.probability_shap.contributions]
    .sort((a, b) => Math.abs(a.contribution) - Math.abs(b.contribution))
    .slice(-10);
  return (
    <>
      <div className="attribution-summary">
        <span>
          参考基线 <b>{pct(result.probability_shap.base_value)}</b>
        </span>
        <ArrowRight size={15} />
        <span>
          当前预测 <b>{pct(result.probability_shap.target_value)}</b>
        </span>
        <Tag bordered={false} color="cyan">
          完整校准管道
        </Tag>
      </div>
      <Chart
        label="当前案例概率空间SHAP贡献"
        height={350}
        hint="每根柱是一个字段对「目标概率」的贡献（单位：百分点）。向右的橙棕色柱推高概率，向左的青色柱降低概率；参考基线 + 全部柱之和 ≈ 当前概率。只展示贡献绝对值最大的 10 个字段。"
        option={{
          grid: { left: 118, right: 45, top: 15, bottom: 35 },
          tooltip: {
            trigger: "axis",
            valueFormatter: (v: unknown) =>
              Number(v) > 0
                ? "+" + (Number(v) * 100).toFixed(2) + " 个百分点"
                : (Number(v) * 100).toFixed(2) + " 个百分点",
          },
          xAxis: {
            type: "value",
            name: "概率贡献",
            nameLocation: "middle",
            nameGap: 26,
            axisLabel: {
              formatter: (v: number) => (v * 100).toFixed(0) + "pp",
            },
            splitLine: { lineStyle: { color: "#edf0f2" } },
          },
          yAxis: {
            type: "category",
            data: data.map((v) => v.label || v.key),
            axisLine: { show: false },
            axisTick: { show: false },
          },
          series: [
            {
              type: "bar",
              barWidth: 17,
              data: data.map((v) => ({
                value: v.contribution,
                itemStyle: {
                  color: v.contribution > 0 ? "#c38a51" : "#318a81",
                  borderRadius: 3,
                },
              })),
              markLine: {
                symbol: "none",
                label: { show: false },
                lineStyle: { color: "#b2bfc6" },
                data: [{ xAxis: 0 }],
              },
            },
          ],
        }}
      />
      <div className="legend-note">
        <i className="legend-square amber" />
        推高目标概率 <i className="legend-square teal" />
        降低目标概率 <span>展示贡献绝对值前10项；完整结果可在下表查看。</span>
      </div>
      <details className="details-table">
        <summary>查看全部字段贡献与数值检查</summary>
        <Table
          size="small"
          rowKey="key"
          pagination={false}
          dataSource={result.probability_shap.contributions}
          scroll={{ x: 440 }}
          columns={[
            { title: "字段", dataIndex: "label" },
            { title: "观察值", dataIndex: "value" },
            {
              title: "概率贡献",
              dataIndex: "contribution",
              render: (v: number) => (
                <span className={v > 0 ? "text-amber" : "text-teal"}>
                  {v > 0 ? "+" : ""}
                  {(v * 100).toFixed(3)} pp
                </span>
              ),
            },
          ]}
        />
        <p className="muted tiny">
          加性残差{" "}
          {result.probability_shap.additivity_residual.toExponential(2)} · 背景{" "}
          {result.probability_shap.background_size} 条 ·{" "}
          {result.probability_shap.permutations} 次排列
        </p>
      </details>
    </>
  );
}


export function PlainSummary({
  prediction,
  evidence,
  dataset,
  onCounterfactual,
  onExplain,
  canExplain,
}: {
  prediction: Prediction;
  evidence?: Evidence<Explanation>;
  dataset?: Dataset;
  onCounterfactual: () => void;
  onExplain?: () => void;
  canExplain?: boolean;
}) {
  const s = prediction.snapshot;
  const contributions = evidence
    ? evidence.result.probability_shap.contributions
    : [];
  const up = [...contributions]
    .filter((c) => c.contribution > 0)
    .sort((a, b) => b.contribution - a.contribution)
    .slice(0, 3);
  const down = [...contributions]
    .filter((c) => c.contribution < 0)
    .sort((a, b) => a.contribution - b.contribution)
    .slice(0, 2);
  const diag = evidence?.result.diagnostics;
  const quality = !diag
    ? "尚未生成解释"
    : diag.reason_codes.length
      ? "有需检查的信号"
      : "解释检查通过";
  const label = s.predicted_class ? s.positive_label : s.negative_label;
  return (
    <section className="plain-summary" aria-label="一句话读懂这个判断">
      <div className="plain-verdict">
        <span className="plain-eyebrow">一句话读懂</span>
        <strong>
          模型判为「{label}」
        </strong>
        <p>
          「{s.positive_label}」概率 <b>{pct(s.probability)}</b>（阈值{" "}
          {pct(s.threshold, 2)}，
          {Math.abs((s.probability - s.threshold) * 100) < 0.01
            ? "贴近阈值（边界案例）"
            : (s.probability >= s.threshold ? "高出阈值 " : "低于阈值 ") +
              Math.abs((s.probability - s.threshold) * 100).toFixed(2) +
              " 个百分点"}
          ）· {s.model_name}
          {dataset ? " · " + dataset.name : ""}
        </p>
      </div>
      <div className="plain-reasons">
        <span className="plain-eyebrow">主要原因</span>
        {evidence ? (
          <div className="plain-chip-row">
            {up.map((c) => (
              <Tag key={c.key} color="gold">
                ▲ 推高：{c.label || c.key} +{(c.contribution * 100).toFixed(1)} pp
              </Tag>
            ))}
            {!up.length && <Tag>没有明显推高项</Tag>}
            {down.map((c) => (
              <Tag key={c.key} color="cyan">
                ▼ 降低：{c.label || c.key} −{Math.abs(c.contribution * 100).toFixed(1)} pp
              </Tag>
            ))}
          </div>
        ) : (
          <p className="muted tiny">
            还没有生成解释。生成后这里会用业务话术列出最关键的 3 个推高因素和 2 个降低因素。
          </p>
        )}
      </div>
      <div className="plain-quality">
        <span className="plain-eyebrow">证据状态</span>
        <Tag
          color={!diag ? "default" : diag.reason_codes.length ? "gold" : "green"}
        >
          {quality}
        </Tag>
        {diag && (
          <small className="muted">
            Top-5 一致度 ≥ {pct(Math.min(...diag.shap_top_k_jaccard))} · LIME
            邻域误差 {diag.lime_independent_mae_mean.toFixed(3)}
          </small>
        )}
        <Space size={6} wrap>
          <Button size="small" onClick={onCounterfactual}>
            改条件看看 <GitBranch size={13} />
          </Button>
          {!evidence && canExplain && onExplain && (
            <Button size="small" type="primary" onClick={onExplain}>
              生成解释
            </Button>
          )}
        </Space>
      </div>
    </section>
  );
}

export function NativeView({ result }: { result: Explanation }) {
  const native = result.native;
  if (native.kind === "actual_tree_path")
    return (
      <div className="tree-path">
        {native.nodes?.map((node) => (
          <div
            className={"path-node " + (node.leaf ? "leaf" : "")}
            key={node.node}
          >
            <span className="node-index">{node.node}</span>
            <div>
              <b>
                {node.leaf
                  ? "到达叶节点"
                  : `${node.feature} ${node.branch} ${node.threshold?.toFixed(3)}`}
              </b>
              <p>
                {node.leaf
                  ? "基础模型的实际叶节点分布"
                  : `当前编码值 ${node.observed?.toFixed(3)}`}{" "}
                · 训练样本数 {node.samples}
              </p>
            </div>
            {node.leaf && <ShieldCheck size={20} />}
          </div>
        ))}
        <p className="muted tiny">{native.note}</p>
      </div>
    );
  if (native.kind === "attention") {
    const maximum = Math.max(
      0.01,
      ...(native.steps || []).flatMap((s) => s.weights),
    );
    return (
      <>
        <Chart
          label="TabNet真实逐步骤特征注意力"
          height={350}
          hint="横轴是字段，纵轴是 TabNet 的步骤，颜色越深表示该步越依赖这个字段（来自真实前向计算的选择掩码）。它说明模型怎么用字段，不等于因果关系。"
          option={{
            grid: { left: 80, right: 20, top: 15, bottom: 125 },
            xAxis: {
              type: "category",
              data: native.features,
              axisLabel: { rotate: 45, fontSize: 10 },
            },
            yAxis: {
              type: "category",
              data: native.steps?.map((s) => "步骤 " + s.step),
            },
            visualMap: {
              min: 0,
              max: maximum,
              orient: "horizontal",
              left: "center",
              bottom: 0,
              inRange: { color: ["#f0f6f4", "#b4d7cd", "#267c75"] },
            },
            tooltip: { position: "top" },
            series: [
              {
                type: "heatmap",
                data: native.steps?.flatMap((s, j) =>
                  s.weights.map((w, i) => [i, j, w]),
                ),
              },
            ],
          }}
        />
        <Alert
          type="info"
          showIcon
          message="来自当前TabNet前向计算的特征选择掩码"
          description={native.note}
        />
      </>
    );
  }
  if (native.kind === "native_additive")
    return (
      <>
        <Descriptions
          size="small"
          items={[
            { key: "scale", label: "解释单位", children: native.output_space },
            {
              key: "base",
              label: "基线",
              children: native.base_value?.toFixed(4),
            },
            {
              key: "target",
              label: "模型原始得分",
              children: native.target_value?.toFixed(4),
            },
          ]}
        />
        <Table
          rowKey="key"
          size="small"
          dataSource={native.contributions}
          pagination={{ pageSize: 10 }}
          scroll={{ x: 420 }}
          columns={[
            { title: "模型项", dataIndex: "key" },
            {
              title: "原生贡献",
              dataIndex: "contribution",
              render: (v: number) => v.toFixed(5),
            },
          ]}
        />
        <p className="muted tiny">
          原生分解解释基础模型得分，之后独立执行概率校准。
        </p>
      </>
    );
  return (
    <NoData
      title="本模型提供后验解释"
      description={native.note || "请查看完整概率管道的特征贡献。"}
    />
  );
}

export function Analysis() {
  const workspace = useWorkspace(),
    active = useCaseWorkspace(),
    navigate = useNavigate(),
    qc = useQueryClient(),
    { message } = App.useApp(),
    [params] = useSearchParams();
  const [drawer, setDrawer] = useState(params.has("new")),
    [modelId, setModelId] = useState(""),
    [job, setJob] = useState(""),
    [exportJob, setExportJob] = useState(""),
    [busy, setBusy] = useState(false);
  const available = workspace.models.filter(
    (m) => m.dataset_id === workspace.datasetId,
  );
  const initializedCase = useRef("");
  const detail = active.detail.data;
  useEffect(() => {
    if (
      detail &&
      detail.dataset_id === workspace.datasetId &&
      initializedCase.current !== detail.id
    ) {
      const historical = detail.predictions[0]?.model_id;
      if (
        !available.length ||
        (historical && !available.some((m) => m.id === historical))
      )
        return;
      setModelId(
        historical || available.find((m) => m.active)?.id || available[0].id,
      );
      initializedCase.current = detail.id;
    } else if (!available.some((m) => m.id === modelId)) {
      setModelId(available.find((m) => m.active)?.id || available[0]?.id || "");
    }
  }, [workspace.datasetId, workspace.models, detail?.id]);
  const prediction = detail?.predictions.find((p) => p.model_id === modelId);
  const evidence = detail?.evidence.find(
    (e) => e.kind === "explanation" && e.prediction_id === prediction?.id,
  ) as Evidence<Explanation> | undefined;
  const exportStatus = useQuery({
    queryKey: ["job", exportJob],
    queryFn: () => api<Job>("/jobs/" + exportJob),
    enabled: !!exportJob,
    refetchInterval: (q) =>
      q.state.data &&
      ["succeeded", "failed", "cancelled"].includes(q.state.data.state)
        ? false
        : 1500,
  });
  async function predict() {
    if (!detail || !modelId) return;
    setBusy(true);
    try {
      await post<Prediction>("/predictions", {
        case_id: detail.id,
        model_id: modelId,
      });
      await refresh();
      message.success("预测已保存为版本快照");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function explain() {
    if (!prediction) return;
    try {
      setJob(
        (
          await post<Job>("/explanations", {
            prediction_id: prediction.id,
            mode: "standard",
            refresh: !!evidence,
          })
        ).id,
      );
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function refresh() {
    await qc.invalidateQueries({ queryKey: ["case", active.caseId] });
    await qc.invalidateQueries({ queryKey: ["cases"] });
    await qc.invalidateQueries({ queryKey: ["overview"] });
  }
  return (
    <>
      <PageTitle
        eyebrow="CASE EXPLORER"
        title="案例分析"
        description="理解一个判断的依据，检查它的证据，再决定如何复核。"
        actions={
          <Space>
            <Button
              icon={<Plus size={16} />}
              disabled={workspace.user.role === "auditor"}
              onClick={() => setDrawer(true)}
            >
              新建案例
            </Button>
            {detail && (
              <Button
                icon={<Download size={16} />}
                disabled={workspace.user.role === "auditor"}
                onClick={() =>
                  post<Job>("/exports", { case_id: detail.id })
                    .then((j) => setExportJob(j.id))
                    .catch((e) => message.error(e.message))
                }
              >
                导出证据
              </Button>
            )}
          </Space>
        }
      />
      <div className="analysis-toolbar">
        <div className="inline">
          <span className="muted">分析案例</span>
          <CasePicker
            cases={active.cases}
            value={active.caseId}
            onChange={active.choose}
          />
          {detail && <StateTag state={detail.state} />}
        </div>
        <div className="inline">
          <Select
            aria-label="选择预测模型"
            style={{ minWidth: 200 }}
            placeholder="选择已训练模型"
            value={modelId || undefined}
            onChange={setModelId}
            options={available.map((m) => ({
              value: m.id,
              label: m.name + (m.active ? " · 已发布" : ""),
            }))}
          />
          <Button
            type="primary"
            icon={<Play size={15} />}
            loading={busy}
            disabled={!detail || !modelId || workspace.user.role === "auditor"}
            onClick={() => void predict()}
          >
            运行预测
          </Button>
        </div>
      </div>
      {job && <JobProgress id={job} onDone={() => void refresh()} />}
      {exportJob && (
        <>
          <JobProgress id={exportJob} />
          {exportStatus.data?.state === "succeeded" && (
            <Button
              href={"/api/v1/exports/" + exportJob + "/download"}
              icon={<Download size={16} />}
            >
              下载案例证据包
            </Button>
          )}
        </>
      )}
      {active.detail.error ? (
        <ErrorView error={active.detail.error} />
      ) : active.detail.isFetching && !detail ? (
        <Loading />
      ) : !detail ? (
        <NoData
          title="选择或创建一个分析案例"
          description="从开发留出记录开始，完成预测、解释和复核的完整流程。"
          action={
            <Button type="primary" onClick={() => setDrawer(true)}>
              创建第一个案例
            </Button>
          }
        />
      ) : (
        <>
          <div className="case-identity">
            <div>
              <h2>{detail.title}</h2>
              <span className="muted tiny">
                {date(detail.created_at)} · 案例 {short(detail.id)} ·
                快照只读，修改条件将创建新案例
              </span>
            </div>
            <Fingerprint value={detail.input_hash} label="输入指纹" />
          </div>
          {prediction ? (
            <>
              <PlainSummary
                prediction={prediction}
                evidence={evidence}
                dataset={workspace.dataset}
                onCounterfactual={() =>
                  navigate("/counterfactual?case=" + detail.id)
                }
                onExplain={() => void explain()}
                canExplain={workspace.user.role !== "auditor"}
              />
              <div className="prediction-band">
                <div
                  className={
                    "probability-ring " +
                    (prediction.snapshot.predicted_class ? "high" : "")
                  }
                >
                  <span>目标概率</span>
                  <strong>{pct(prediction.snapshot.probability)}</strong>
                  <small>{prediction.snapshot.positive_label}</small>
                </div>
                <div className="prediction-copy">
                  <Tag
                    color={
                      prediction.snapshot.predicted_class ? "gold" : "cyan"
                    }
                  >
                    {prediction.snapshot.predicted_class
                      ? prediction.snapshot.positive_label
                      : prediction.snapshot.negative_label}
                  </Tag>
                  <h3>
                    {prediction.snapshot.predicted_class
                      ? "建议结合关键因素进一步复核"
                      : "模型判断位于分类阈值以下"}
                  </h3>
                  <p>
                    冻结阈值 {pct(prediction.snapshot.threshold)} · 基础概率{" "}
                    {pct(prediction.snapshot.base_probability)} → 校准概率{" "}
                    {pct(prediction.snapshot.probability)}
                  </p>
                  <Fingerprint
                    value={prediction.snapshot.model_checksum}
                    label={prediction.snapshot.model_name}
                  />
                </div>
                <div className="prediction-actions">
                  <Button
                    type="primary"
                    icon={<Sparkles size={15} />}
                    disabled={workspace.user.role === "auditor"}
                    onClick={() => void explain()}
                  >
                    {evidence ? "重新计算解释" : "生成完整解释"}
                  </Button>
                  <Button
                    icon={<GitBranch size={15} />}
                    onClick={() =>
                      navigate("/counterfactual?case=" + detail.id)
                    }
                  >
                    条件对照
                  </Button>
                  <Button
                    icon={<FileCheck size={15} />}
                    onClick={() => navigate("/reviews?case=" + detail.id)}
                  >
                    进入复核
                  </Button>
                </div>
              </div>
              <div className="columns-analysis">
                <Panel
                  title="判断依据"
                  subtitle={
                    evidence
                      ? "模型与原始字段对齐的解释证据"
                      : "生成解释后查看关键因素、原生结构与质量诊断"
                  }
                  extra={evidence && <Tag color="cyan">解释已计算</Tag>}
                >
                  {evidence ? (
                    <Tabs
                      items={[
                        {
                          key: "shap",
                          label: "概率贡献",
                          children: <Attribution result={evidence.result} />,
                        },
                        {
                          key: "native",
                          label:
                            evidence.result.native.kind === "attention"
                              ? "注意力"
                              : "模型原生解释",
                          children: <NativeView result={evidence.result} />,
                        },
                        {
                          key: "lime",
                          label: "局部近似",
                          children: (
                            <>
                              <Alert
                                type="info"
                                message="LIME提供局部规则视角，系数含义与SHAP贡献不同。"
                              />
                              <Table
                                rowKey="condition"
                                pagination={false}
                                size="small"
                                dataSource={evidence.result.lime.conditions}
                                scroll={{ x: 380 }}
                                columns={[
                                  { title: "局部条件", dataIndex: "condition" },
                                  {
                                    title: "代理系数",
                                    dataIndex: "coefficient",
                                    render: (v: number) => v.toFixed(4),
                                  },
                                ]}
                              />
                              <p className="muted">
                                独立邻域加权 MAE：
                                {evidence.result.lime.independent_weighted_mae.toFixed(
                                  4,
                                )}
                              </p>
                            </>
                          ),
                        },
                      ]}
                    />
                  ) : (
                    <NoData
                      title="等待生成解释"
                      description="系统将计算概率空间SHAP、LIME、原生结构和重复稳定性诊断。"
                      action={
                        <Button
                          icon={<ScanLine size={16} />}
                          onClick={() => void explain()}
                          disabled={workspace.user.role === "auditor"}
                        >
                          开始解释计算
                        </Button>
                      }
                    />
                  )}
                </Panel>
                <div>
                  <Panel title="证据状态" subtitle="风险程度与解释质量分别查看">
                    {evidence ? (
                      <>
                        <div className="diagnostic-status">
                          <ShieldCheck size={24} />
                          <div>
                            <b>
                              {evidence.result.diagnostics.reason_codes.length
                                ? "存在需要检查的信号"
                                : "诊断检查已完成"}
                            </b>
                            <small>
                              {evidence.result.diagnostics.repeats} 次随机重复 ·{" "}
                              {evidence.result.seconds.toFixed(1)} 秒
                            </small>
                          </div>
                        </div>
                        <div className="diagnostic-list">
                          <div>
                            <span>最小 Top-5 重合度</span>
                            <b>
                              {pct(
                                Math.min(
                                  ...evidence.result.diagnostics
                                    .shap_top_k_jaccard,
                                ),
                              )}
                            </b>
                          </div>
                          <div>
                            <span>LIME 独立邻域 MAE</span>
                            <b>
                              {evidence.result.diagnostics.lime_independent_mae_mean.toFixed(
                                4,
                              )}
                            </b>
                          </div>
                          <div>
                            <span>参考数据距离</span>
                            <b>
                              {evidence.result.diagnostics.reference_distance.toFixed(
                                3,
                              )}
                            </b>
                          </div>
                        </div>
                        {evidence.result.diagnostics.reason_codes.map(
                          (reason) => (
                            <Tag color="gold" key={reason}>
                              {reason}
                            </Tag>
                          ),
                        )}
                        <p className="muted tiny">
                          诊断是指定设置下的检查结果，不等同于已验证的个体可信度。
                        </p>
                        <Button
                          block
                          onClick={() =>
                            navigate("/diagnosis?case=" + detail.id)
                          }
                        >
                          查看完整诊断 <ArrowRight size={14} />
                        </Button>
                      </>
                    ) : (
                      <p className="muted">
                        解释尚未计算，当前不对解释质量作通过判断。
                      </p>
                    )}
                  </Panel>
                  <Panel
                    title="输入记录"
                    subtitle="原始业务字段 · 与当前快照绑定"
                  >
                    <div className="input-summary">
                      {workspace.dataset?.fields
                        .filter((f) =>
                          [
                            "LIMIT_BAL",
                            "AGE",
                            "PAY_0",
                            "BILL_AMT1",
                            "PAY_AMT1",
                            "contact",
                            "campaign",
                            "previous",
                          ].includes(f.key),
                        )
                        .map((f) => (
                          <div key={f.key}>
                            <span>{f.label}</span>
                            <b>
                              {typeof detail.input[f.key] === "number"
                                ? Number(detail.input[f.key]).toLocaleString()
                                : detail.input[f.key]}{" "}
                              <small>{f.unit}</small>
                            </b>
                          </div>
                        ))}
                    </div>
                    <details>
                      <summary>查看全部字段</summary>
                      <Descriptions
                        column={1}
                        size="small"
                        items={workspace.dataset?.fields.map((f) => ({
                          key: f.key,
                          label: f.label,
                          children: String(detail.input[f.key]),
                        }))}
                      />
                    </details>
                  </Panel>
                </div>
              </div>
              {workspace.dataset?.task === "credit" && (
                <Panel
                  title="六个月历史记录"
                  subtitle="按时间从4月到9月排列；金额单位为NT$"
                >
                  <Chart
                    label="六个月账单与已还金额"
                    height={260}
                    option={{
                      color: ["#537c9e", "#2d8a7b"],
                      grid: { left: 70, right: 25, top: 35, bottom: 25 },
                      legend: { top: 0 },
                      tooltip: { trigger: "axis" },
                      xAxis: {
                        type: "category",
                        data: ["4月", "5月", "6月", "7月", "8月", "9月"],
                      },
                      yAxis: {
                        type: "value",
                        splitLine: { lineStyle: { color: "#edf1f3" } },
                      },
                      series: [
                        {
                          type: "line",
                          name: "账单金额",
                          smooth: 0.15,
                          symbolSize: 5,
                          data: [6, 5, 4, 3, 2, 1].map((i) =>
                            Number(detail.input["BILL_AMT" + i]),
                          ),
                        },
                        {
                          type: "bar",
                          name: "已还金额",
                          barMaxWidth: 26,
                          itemStyle: { borderRadius: [4, 4, 0, 0] },
                          data: [6, 5, 4, 3, 2, 1].map((i) =>
                            Number(detail.input["PAY_AMT" + i]),
                          ),
                        },
                      ],
                    }}
                  />
                </Panel>
              )}
            </>
          ) : (
            <NoData
              title="准备好查看模型判断"
              description="选择与案例数据版本匹配的模型，运行预测后开始解释分析。"
              action={
                !available.length ? (
                  <Button onClick={() => navigate("/models")}>
                    前往训练模型
                  </Button>
                ) : (
                  <Button
                    type="primary"
                    onClick={() => void predict()}
                    loading={busy}
                    disabled={workspace.user.role === "auditor"}
                  >
                    运行预测
                  </Button>
                )
              }
            />
          )}
        </>
      )}
      <NewCaseDrawer
        open={drawer}
        onClose={() => setDrawer(false)}
        onCreated={(id) => active.choose(id)}
      />
    </>
  );
}
