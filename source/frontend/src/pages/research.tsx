import historicalIds from "../historical.json";
const originalRuns = new Set(historicalIds);
import { Reliability } from "../reliability";
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Input,
  InputNumber,
  Modal,
  Select,
  Slider,
  Space,
  Table,
  Tag,
} from "antd";
import {
  Activity,
  ArrowRight,
  Boxes,
  CheckCircle2,
  Download,
  LockKeyhole,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api, date, pct, post, short, terminal } from "../api";
import { Chart } from "../chart";
import { ExperimentResults, ReviewPolicies } from "../experiment-results";
import {
  ErrorView,
  Fingerprint,
  JobProgress,
  Loading,
  NoData,
  PageTitle,
  Panel,
  StateTag,
  Stat,
} from "../components";
import { useWorkspace } from "../workbench";
import { isStaticDemo } from "../staticApi";
import { CasePicker, NativeView, useCaseWorkspace } from "./analysis";
import type {
  Candidate,
  Case,
  Counterfactual,
  Evidence,
  Experiment,
  Explanation,
  Job,
  Model,
  Prediction,
} from "../types";

export function CounterfactualLab() {
  const { user, dataset } = useWorkspace(),
    active = useCaseWorkspace(),
    qc = useQueryClient(),
    navigate = useNavigate(),
    { message } = App.useApp();
  const [mode, setMode] = useState("historical"),
    [locked, setLocked] = useState<string[]>([]),
    [maxChanges, setMaxChanges] = useState(3),
    [margin, setMargin] = useState(0.03),
    [job, setJob] = useState(""),
    [budget, setBudget] = useState(6000);
  const [variant,setVariant]=useState("v2"),[risk,setRisk]=useState(10);
  const [ranges, setRanges] = useState<Record<string, [number, number]>>({});
  const detail = active.detail.data,
    prediction = detail?.predictions[0];
  const evidence = detail?.evidence.find(
    (e) =>
      e.kind === "counterfactual" &&
      e.prediction_id === prediction?.id &&
      (e.result as Counterfactual).mode === mode,
  ) as Evidence<Counterfactual> | undefined;
  const jobState = useQuery({
    queryKey: ["job", job],
    queryFn: () => api<Job>("/jobs/" + job),
    enabled: !!job,
    refetchInterval: (q) =>
      q.state.data && terminal(q.state.data.state) ? false : 1500,
  });
  const running = !!job && !terminal(jobState.data?.state || "queued");
  useEffect(() => setRanges({}), [dataset?.id]);
  useEffect(
    () =>
      setLocked(
        dataset?.fields.filter((f) => f.locked).map((f) => f.key) || [],
      ),
    [dataset?.id],
  );
  async function generate() {
    if (!prediction) return;
    try {
      const task = await post<Job>("/counterfactuals", {
        prediction_id: prediction.id, variant:mode==="historical"?variant:"legacy", risk:risk/100,
        mode,
        locked,
        permitted_ranges: ranges,
        max_changes: maxChanges,
        margin,
        budget,
        count: 3,
        seconds: 30,
        robust: true,
        support: true,
      });
      setJob(task.id);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function save(candidate: Candidate, index: number) {
    if (!detail || !prediction) return;
    try {
      const item = await post<Case>("/cases", {
        dataset_id: detail.dataset_id,
        title: `${detail.title} · 条件对照 ${index + 1}`,
        values: candidate.values,
        parent_id: detail.id,
      });
      await post("/predictions", {
        case_id: item.id,
        model_id: prediction.model_id,
      });
      await qc.invalidateQueries({ queryKey: ["cases"] });
      navigate("/analysis?case=" + item.id);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  useEffect(()=>setJob(""),[prediction?.id,mode]);
  const result = job ? detail?.evidence.find(e=>e.job_id===job && e.prediction_id===prediction?.id)?.result as Counterfactual|undefined : evidence?.result;
  return (
    <>
      <PageTitle
        eyebrow="COUNTERFACTUAL STUDIO"
        title="条件对照实验室"
        description="在明确的约束下，探索哪些不同条件会改变当前模型的判断。"
        actions={
          <CasePicker
            cases={active.cases}
            value={active.caseId}
            onChange={active.choose}
          />
        }
      />
      {!prediction ? (
        <NoData
          title="请先完成案例预测"
          description="条件对照需要引用明确的预测、模型与阈值。"
          action={
            <Button
              onClick={() =>
                navigate(
                  "/analysis" + (active.caseId ? "?case=" + active.caseId : ""),
                )
              }
            >
              前往案例分析
            </Button>
          }
        />
      ) : (
        <>
          <Alert
            type="info"
            showIcon
            message="历史条件对照与当前行动是两种不同的问题"
            description="本数据主要包含过去的观察记录。对照结果说明模型如何响应不同输入，不表示现在执行这些变化会产生同样的现实结果。"
          />
          <div className="columns-lab">
            <Panel title="搜索条件" subtitle="原始记录、锁定字段与目标间隔">
              {!isStaticDemo() && mode==="historical"&&<div className="form-row">
<label>搜索方法</label><Select aria-label="搜索方法" style={{width:"100%"}} value={variant} onChange={setVariant} options={[{value:"v2",label:"V2 自适应稳健搜索"},{value:"compare",label:"V2 与 C5 同条件比较"},{value:"bounds",label:"仅检查目标可达性"},{value:"legacy",label:"经典 C5"}]}/>
{["v2","compare"].includes(variant)&&<><label>允许失效率 {risk}%</label><Slider ariaLabelForHandle="允许失效率" min={8} max={40} value={risk} onChange={setRisk}/><small>只对指定模拟扰动有效。比较时各方法独享一份预算。</small></>}</div>}
<div className="lab-source">
                <span>当前预测</span>
                <b>{pct(prediction.snapshot.probability)}</b>
                <small>
                  {prediction.snapshot.model_name} · 阈值{" "}
                  {pct(prediction.snapshot.threshold)}
                </small>
              </div>
              <div className="form-row">
                <label>对照模式</label>
                <Select
                  aria-label="对照模式"
                  value={mode}
                  style={{ width: "100%" }}
                  onChange={setMode}
                  options={[
                    { value: "historical", label: "历史条件对照" },
                    { value: "action", label: "当前行动检查" },
                  ]}
                />
              </div>
              <div className="form-row">
                <label className="inline">
                  <LockKeyhole size={14} />
                  锁定字段
                </label>
                <Select
                  aria-label="锁定字段"
                  mode="multiple"
                  value={locked}
                  style={{ width: "100%" }}
                  onChange={setLocked}
                  options={dataset?.fields.map((f) => ({
                    value: f.key,
                    label: f.label,
                    disabled: f.locked,
                  }))}
                />
              </div>
              <div className="form-row">
                <label>数值字段允许范围</label>
                <Select
                  aria-label="添加数值范围约束"
                  placeholder="选择需要限制范围的字段"
                  value={null}
                  style={{ width: "100%" }}
                  options={dataset?.fields
                    .filter(
                      (f) =>
                        f.in_model &&
                        f.type === "number" &&
                        !ranges[f.key] &&
                        !locked.includes(f.key),
                    )
                    .map((f) => ({ value: f.key, label: f.label }))}
                  onChange={(key: string) => {
                    const original = Number(detail?.input[key] ?? 0);
                    setRanges({ ...ranges, [key]: [original, original] });
                  }}
                />
                {Object.entries(ranges).map(([key, bounds]) => (
                  <div key={key} style={{ marginTop: 8 }}>
                    <span>
                      {dataset?.fields.find((f) => f.key === key)?.label}
                    </span>
                    <Space.Compact style={{ width: "100%" }}>
                      <InputNumber
                        aria-label={`${key}允许下限`}
                        value={bounds[0]}
                        onChange={(v) =>
                          setRanges({
                            ...ranges,
                            [key]: [v ?? bounds[0], bounds[1]],
                          })
                        }
                        style={{ width: "40%" }}
                      />
                      <InputNumber
                        aria-label={`${key}允许上限`}
                        value={bounds[1]}
                        onChange={(v) =>
                          setRanges({
                            ...ranges,
                            [key]: [bounds[0], v ?? bounds[1]],
                          })
                        }
                        style={{ width: "40%" }}
                      />
                      <Button
                        aria-label={`移除${key}范围`}
                        onClick={() =>
                          setRanges(
                            Object.fromEntries(
                              Object.entries(ranges).filter(([k]) => k !== key),
                            ),
                          )
                        }
                      >
                        移除
                      </Button>
                    </Space.Compact>
                  </div>
                ))}
              </div>
              <div className="form-row">
                <label>
                  最多变化字段 <b>{maxChanges}</b>
                </label>
                <Slider
                  ariaLabelForHandle="最多变化字段"
                  min={1}
                  max={8}
                  value={maxChanges}
                  onChange={setMaxChanges}
                />
              </div>
              <div className="form-row">
                <label>目标与分类阈值的间隔</label>
                <InputNumber
                  aria-label="目标与分类阈值的间隔"
                  min={0}
                  max={0.2}
                  step={0.01}
                  value={margin}
                  onChange={(v) => setMargin(v ?? 0.03)}
                  style={{ width: "100%" }}
                />
              </div>
              <div className="form-row">
                <label>生成调用预算</label>
                <Select
                  aria-label="生成调用预算"
                  style={{ width: "100%" }}
                  value={budget}
                  onChange={setBudget}
                  options={[3000, 6000, 12000].map((v) => ({
                    value: v,
                    label: v.toLocaleString() + " 次",
                  }))}
                />
              </div>
              <div className="notice-line">
                <ShieldCheck size={16} />
                硬约束校验、候选筛选与独立审计分别记录。
              </div>
              <Button
                type="primary"
                block
                icon={<Sparkles size={16} />}
                loading={running}
                disabled={user.role === "auditor"}
                onClick={() => void generate()}
              >
                生成条件对照
              </Button>
            </Panel>
            <div>
              {job && (
                <JobProgress
                  id={job}
                  onDone={() =>
                    void qc.invalidateQueries({
                      queryKey: ["case", active.caseId],
                    })
                  }
                />
              )}
              <Reliability value={result}/>
              <Panel
                title="候选方案"
                subtitle="比较变化内容、距离与独立压力测试结果"
                extra={
                  result && (
                    <Tag color="cyan">{result.candidates.length} 个候选</Tag>
                  )
                }
              >
                {!result ? (
                  <NoData
                    title={running?"正在计算当前条件":"设置条件后开始搜索"}
                    description="系统将返回真实候选，或明确说明当前预算与约束下未找到结果。"
                  />
                ) : !result.candidates.length ? (
                  <>
                    <Alert
                      type="warning"
                      showIcon
                      message={
                        result.status === "no_actionable_features"
                          ? "当前没有可执行变量"
                          : "当前没有返回候选，详见计算状态"
                      }
                      description={result.message}
                    />
                    <div className="result-meta">
                      状态：{result.status} · 生成调用 {result.generation_calls}{" "}
                      · 用时 {result.seconds.toFixed(1)} 秒
                    </div>
                  </>
                ) : (
                  <>
                    <div className="candidate-list">
                      {result.candidates.map((candidate, index) => (
                        <article className="candidate" key={index}>
                          <div className="inline between">
                            <span className="candidate-label">
                              方案 {String(index + 1).padStart(2, "0")}
                            </span>
                            <Tag
                              icon={<CheckCircle2 size={12} />}
                              color="green"
                            >
                              硬约束通过
                            </Tag>
                          </div>
                          {(candidate as Candidate & {verdict?:string}).verdict&&<Tag color={(candidate as Candidate & {verdict?:string}).verdict==="pass"?"green":"orange"}>{(candidate as Candidate & {verdict?:string}).verdict==="pass"?"统计筛选通过":"经验候选 · 未通过统计筛选"}</Tag>}
<div className="candidate-probability">
                            <span>{pct(result.original_probability)}</span>
                            <ArrowRight size={17} />
                            <strong>{pct(candidate.probability)}</strong>
                          </div>
                          <Table
                            rowKey="key"
                            size="small"
                            pagination={false}
                            dataSource={candidate.changes}
                            scroll={{ x: 560 }}
                            columns={[
                              { title: "变化字段", dataIndex: "label" },
                              {
                                title: "原值",
                                dataIndex: "before",
                                render: (v: string | number) =>
                                  typeof v === "number"
                                    ? v.toLocaleString()
                                    : v,
                              },
                              {
                                title: "对照值",
                                dataIndex: "after",
                                render: (v: string | number) => (
                                  <b className="text-teal">
                                    {typeof v === "number"
                                      ? v.toLocaleString()
                                      : v}
                                  </b>
                                ),
                              },
                            ]}
                          />
                          <div className="candidate-metrics">
                            <div>
                              <span>变化字段</span>
                              <b>{candidate.changed}</b>
                            </div>
                            <div>
                              <span>归一化距离</span>
                              <b>{candidate.distance.toFixed(2)}</b>
                            </div>
                            <div>
                              <span>独立压力有效率</span>
                              <b>{pct(candidate.input_stress_validity)}</b>
                            </div>
                          </div>
                          <p className="muted tiny">
                            压力有效率来自{(candidate as Candidate & {audit_policy?:{n:number}}).audit_policy?.n??20}次指定模拟条件；模型重拟合审计：
                            {candidate.model_audit.length
                              ? `${candidate.model_audit.length} 个独立版本，间隔保持率 ${pct(candidate.model_update_validity ?? 0)}`
                              : "尚无独立版本"}
                            。
                          </p>
                          <Button
                            block
                            disabled={user.role === "auditor"}
                            onClick={() => void save(candidate, index)}
                          >
                            另存为对照案例 <ArrowRight size={15} />
                          </Button>
                        </article>
                      ))}
                    </div>
                    <p className="muted tiny">
                      生成调用 {result.generation_calls.toLocaleString()} ·
                      独立审计调用 {result.audit_calls.toLocaleString()} ·{" "}
                      {result.seconds.toFixed(1)} 秒。历史对照不构成行动建议。
                    </p>
                  </>
                )}
              </Panel>
            </div>
          </div>
        </>
      )}
    </>
  );
}

export function Models() {
  const { user, dataset, models } = useWorkspace(),
    qc = useQueryClient(),
    { message } = App.useApp();
  const [selected, setSelected] = useState(""),
    [trainOpen, setTrainOpen] = useState(false),
    [families, setFamilies] = useState<string[]>([
      "logistic",
      "tree",
      "xgboost",
      "ebm",
    ]),
    [profile, setProfile] = useState("development"),
    [job, setJob] = useState(""),
    [busy, setBusy] = useState(false);
  const available = models.filter((m) => m.dataset_id === dataset?.id),
    model =
      available.find((m) => m.id === selected) ||
      available.find((m) => m.active) ||
      available[0];
  const familiesMap = {
    logistic: "逻辑回归",
    tree: "浅层决策树",
    ebm: "EBM",
    xgboost: "XGBoost",
    tabnet: "TabNet",
    ft_transformer: "FT-Transformer",
  };
  async function train() {
    if (!dataset) return;
    setBusy(true);
    try {
      const result = await post<Job>("/training", {
        dataset_id: dataset.id,
        families,
        profile,
        seeds: profile === "research" ? [17, 29, 43, 71, 101] : [17],
      });
      setJob(result.id);
      setTrainOpen(false);
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function publish(id: string) {
    try {
      await post("/models/" + id + "/publish", {});
      await qc.invalidateQueries({ queryKey: ["models"] });
      await qc.invalidateQueries({ queryKey: ["overview"] });
      message.success("完整模型包已验证并发布");
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <>
      <PageTitle
        eyebrow="MODEL INTELLIGENCE"
        title="模型与全局解释"
        description="比较不同模型的实际表现，查看它们依赖的因素与发布依据。"
        actions={
          user.role === "admin" && (
            <Button
              type="primary"
              icon={<PlusIcon />}
              onClick={() => setTrainOpen(true)}
              disabled={!dataset}
            >
              创建训练任务
            </Button>
          )
        }
      />
      {job && (
        <JobProgress
          id={job}
          onDone={() => {
            void qc.invalidateQueries({ queryKey: ["models"] });
            void qc.invalidateQueries({ queryKey: ["experiments"] });
          }}
        />
      )}
      <Panel
        title="模型版本"
        subtitle="当前数据版本 · 指标来自开发策略留出D_gate，不是最终测试成绩"
      >
        <Table
          rowKey="id"
          dataSource={available}
          pagination={{ pageSize: 8 }}
          onRow={(record) => ({
            onClick: () => setSelected(record.id),
            className: record.id === model?.id ? "selected-row" : "",
          })}
          scroll={{ x: 900 }}
          columns={[
            {
              title: "模型",
              dataIndex: "name",
              render: (v: string, m: Model) => (
                <div>
                  <b>{v}</b>
                  <small className="block muted">
                    {short(m.id)} · seed {m.manifest.seed}
                    {m.active ? " · 当前默认" : ""}
                  </small>
                </div>
              ),
            },
            {
              title: "状态",
              dataIndex: "state",
              render: (v: string) => <StateTag state={v} />,
            },
            {
              title: "AP",
              render: (_: unknown, m: Model) =>
                m.manifest.metrics.average_precision.toFixed(3),
            },
            {
              title: "ROC-AUC",
              render: (_: unknown, m: Model) =>
                m.manifest.metrics.roc_auc.toFixed(3),
            },
            {
              title: "Recall",
              render: (_: unknown, m: Model) => pct(m.manifest.metrics.recall),
            },
            {
              title: "Brier",
              render: (_: unknown, m: Model) =>
                m.manifest.metrics.brier.toFixed(4),
            },
            {
              title: "训练时间",
              render: (_: unknown, m: Model) =>
                m.manifest.training_seconds.toFixed(1) + "s",
            },
            {
              title: "操作",
              render: (_: unknown, m: Model) =>
                user.role === "admin" ? (
                  <Button
                    size="small"
                    disabled={m.active}
                    onClick={(e) => {
                      e.stopPropagation();
                      void publish(m.id);
                    }}
                  >
                    {m.active ? "已发布" : "验证并发布"}
                  </Button>
                ) : (
                  <Tag>只读</Tag>
                ),
            },
          ]}
        />
      </Panel>
      {model && (
        <>
          <div className="model-detail-heading">
            <div>
              <h2>{model.name}</h2>
              <p className="muted">
                {model.manifest.evaluation_note} · n=
                {model.manifest.metrics.n.toLocaleString()} · 训练配置{" "}
                {model.manifest.profile}
              </p>
            </div>
            <Fingerprint value={model.checksum} />
          </div>
          <div className="columns-equal">
            <Panel
              title="原生特征重要性"
              subtitle="不同模型的幅度定义不同，请在当前模型内解释"
            >
              {model.manifest.global_importance.some((v) => v.value > 0) ? (
                <Chart
                  label="当前模型原生全局重要性"
                  height={340}
                  hint="该模型自己定义的特征重要性（不同模型幅度口径不同，只在当前模型内比较）。条形越长，说明该字段对这个模型的整体判断影响越大。"
                  option={{
                    grid: { left: 125, right: 35, top: 10, bottom: 25 },
                    xAxis: {
                      type: "value",
                      splitLine: { lineStyle: { color: "#edf1f3" } },
                    },
                    yAxis: {
                      type: "category",
                      data: [...model.manifest.global_importance.slice(0, 10)]
                        .reverse()
                        .map((v) => v.label),
                      axisLine: { show: false },
                      axisTick: { show: false },
                    },
                    tooltip: { trigger: "axis" },
                    series: [
                      {
                        type: "bar",
                        data: [...model.manifest.global_importance.slice(0, 10)]
                          .reverse()
                          .map((v) => v.value),
                        barWidth: 18,
                        itemStyle: {
                          color: "#267c75",
                          borderRadius: [0, 4, 4, 0],
                        },
                      },
                    ],
                  }}
                />
              ) : (
                <NoData
                  title="该结构不定义这一原生幅度"
                  description="可在实验中心运行模型无关解释审计，计算可追溯的全局贡献。"
                />
              )}
            </Panel>
            <Panel
              title="概率校准"
              subtitle="独立校准后的开发留出概率与观测比例"
            >
              <Chart
                label="校准曲线与理想对角线"
                height={340}
                hint="横轴是模型给出的概率，纵轴是实际观测到的正类比例。点越贴近虚线对角线，说明概率越可信（例如说 20% 的那批样本真的有约 20% 为正）。"
                option={{
                  color: ["#267c75", "#b7c3ca"],
                  legend: { bottom: 0 },
                  grid: { left: 50, right: 20, top: 20, bottom: 60 },
                  tooltip: { trigger: "axis" },
                  xAxis: {
                    type: "value",
                    min: 0,
                    max: 1,
                    name: "预测概率",
                    nameLocation: "middle",
                    nameGap: 28,
                  },
                  yAxis: { type: "value", min: 0, max: 1, name: "观测比例" },
                  series: [
                    {
                      name: "校准后",
                      type: "line",
                      data: model.manifest.metrics.calibration.map((b) =>
                        b.prediction === null
                          ? [null, null]
                          : [b.prediction, b.observed],
                      ),
                      connectNulls: false,
                      symbolSize: 7,
                    },
                    {
                      name: "理想参照",
                      type: "line",
                      data: [
                        [0, 0],
                        [1, 1],
                      ],
                      symbol: "none",
                      lineStyle: { type: "dashed" },
                    },
                  ],
                }}
              />
            </Panel>
          </div>
          <div className="columns-equal">
            <Panel
              title="PR 曲线"
              subtitle="横轴Recall，纵轴Precision；正类按数据任务定义"
            >
              <Chart
                label="开发留出PR曲线"
                height={280}
                hint="横轴是召回率（抓到多少真正的正类），纵轴是精确率（抓到的有多少真是正类）。曲线越往右上角鼓，模型排序能力越好；曲线下方面积（AP）是汇总指标。"
                option={{
                  grid: { left: 45, right: 20, top: 15, bottom: 35 },
                  tooltip: { trigger: "axis" },
                  xAxis: { type: "value", min: 0, max: 1, name: "Recall" },
                  yAxis: { type: "value", min: 0, max: 1, name: "Precision" },
                  series: [
                    {
                      type: "line",
                      showSymbol: false,
                      lineStyle: { width: 2.5, color: "#267c75" },
                      areaStyle: { color: "#267c7510" },
                      data: model.manifest.metrics.pr_curve.recall.map(
                        (v, i) => [
                          v,
                          model.manifest.metrics.pr_curve.precision[i],
                        ],
                      ),
                    },
                  ],
                }}
              />
            </Panel>
            <Panel
              title="模型包与能力"
              subtitle="预测、解释和复核始终引用同一模型包"
            >
              <div className="capabilities">
                {Object.entries(model.manifest.capabilities).map(
                  ([key, value]) => (
                    <Tag key={key} color={value ? "cyan" : "default"}>
                      {(
                        {
                          native_path: "真实树路径",
                          attention: "TabNet注意力",
                          tree_shap: "快速TreeSHAP",
                          probability_shap: "概率空间SHAP",
                          lime: "LIME局部解释",
                        } as Record<string, string>
                      )[key] || key}{" "}
                      {value ? "✓" : "—"}
                    </Tag>
                  ),
                )}
              </div>
              <div className="diagnostic-list">
                <div>
                  <span>分类阈值</span>
                  <b>{pct(model.manifest.threshold)}</b>
                </div>
                <div>
                  <span>模型包大小</span>
                  <b>
                    {(model.manifest.size_bytes / 1024 / 1024).toFixed(2)} MB
                  </b>
                </div>
                <div>
                  <span>进入模型的原始字段</span>
                  <b>{model.manifest.feature_names.length}</b>
                </div>
                <div>
                  <span>实验追踪</span>
                  <b>
                    {model.manifest.mlflow_run_id
                      ? short(model.manifest.mlflow_run_id)
                      : "记录状态待检查"}
                  </b>
                </div>
              </div>
              {model.manifest.tracking_error && (
                <Alert
                  type="warning"
                  message="实验追踪出现异常，运行明细仍已保存"
                  description={model.manifest.tracking_error}
                />
              )}
              <details>
                <summary>训练配置与包信息</summary>
                <pre>{JSON.stringify(model.manifest.config, null, 2)}</pre>
              </details>
            </Panel>
          </div>
        </>
      )}
      <Modal
        title="创建真实训练任务"
        open={trainOpen}
        onCancel={() => setTrainOpen(false)}
        onOk={() => void train()}
        confirmLoading={busy}
        okButtonProps={{ disabled: !families.length }}
        okText="开始训练"
      >
        <p className="muted">
          使用当前数据版本的固定分区进行模型拟合、选择、独立校准和阈值选择，保持最终测试集封存。
        </p>
        <div className="form-row">
          <label>模型类型</label>
          <Checkbox.Group
            value={families}
            onChange={(v) => setFamilies(v as string[])}
            options={Object.entries(familiesMap).map(([value, label]) => ({
              value,
              label,
            }))}
          />
        </div>
        <div className="form-row">
          <label>实验配置</label>
          <Select
            style={{ width: "100%" }}
            value={profile}
            onChange={setProfile}
            options={[
              {
                value: "development",
                label: "开发验证 · 单种子与固定初始配置",
              },
              {
                value: "research",
                label: "研究配置 · 多配置对照与5个固定种子",
              },
            ]}
          />
        </div>
        <Alert
          type="info"
          message="训练结果会保留为候选版本，发布前执行完整包检查。"
        />
      </Modal>
    </>
  );
}
function PlusIcon() {
  return <Boxes size={16} />;
}

export function Diagnosis() {
  const active = useCaseWorkspace(),
    navigate = useNavigate();
  const detail = active.detail.data,
    prediction = detail?.predictions[0];
  const evidence = detail?.evidence.find(
    (e) => e.kind === "explanation" && e.prediction_id === prediction?.id,
  ) as Evidence<Explanation> | undefined;
  const result = evidence?.result;
  return (
    <>
      <PageTitle
        eyebrow="EXPLANATION DIAGNOSTICS"
        title="解释诊断"
        description="解释是否稳定、局部近似是否准确，都需要独立检查。"
        actions={
          <CasePicker
            cases={active.cases}
            value={active.caseId}
            onChange={active.choose}
          />
        }
      />
      {!result ? (
        <NoData
          title="当前案例尚未生成解释诊断"
          description="在案例分析中生成完整解释，再查看真实诊断结果。"
          action={
            <Button
              type="primary"
              onClick={() =>
                navigate(
                  "/analysis" + (active.caseId ? "?case=" + active.caseId : ""),
                )
              }
            >
              前往解释分析
            </Button>
          }
        />
      ) : (
        <>
          <Alert
            type={result.diagnostics.reason_codes.length ? "warning" : "info"}
            showIcon
            message={
              result.diagnostics.reason_codes.length
                ? "检测到需要进一步检查的信号"
                : "指定设置下的诊断已完成"
            }
            description="这些指标描述解释的数值性质和近似行为，不构成个体预测正确性的保证。"
          />
          <div className="stats-grid">
            <Stat
              label="Top-5 最小重合度"
              value={pct(Math.min(...result.diagnostics.shap_top_k_jaccard))}
              note={`${result.diagnostics.repeats} 次随机重复`}
              icon={<RefreshCw size={18} />}
            />
            <Stat
              label="独立局部 MAE"
              value={result.diagnostics.lime_independent_mae_mean.toFixed(4)}
              note="在未参与代理回归的参考邻域上评价"
              icon={<Activity size={18} />}
            />
            <Stat
              label="SHAP 加性残差"
              value={result.probability_shap.additivity_residual.toExponential(
                1,
              )}
              note="基线与贡献重构同一概率输出"
              icon={<CheckCircle2 size={18} />}
            />
            <Stat
              label="解释与诊断用时"
              value={result.seconds.toFixed(1) + "s"}
              note="包含实际计算，保留预算与种子"
              icon={<Sparkles size={18} />}
            />
          </div>
          <div className="columns-equal">
            <Panel
              title="重复采样的贡献波动"
              subtitle="每个原始字段在重复SHAP计算中的标准差"
            >
              <Chart
                label="SHAP重复贡献标准差"
                height={330}
                option={{
                  grid: { left: 110, right: 25, top: 15, bottom: 25 },
                  xAxis: { type: "value" },
                  yAxis: {
                    type: "category",
                    data: result.probability_shap.contributions.map(
                      (v) => v.key,
                    ),
                    axisTick: { show: false },
                    axisLine: { show: false },
                  },
                  tooltip: { trigger: "axis" },
                  series: [
                    {
                      type: "bar",
                      barWidth: 11,
                      data: result.diagnostics.shap_contribution_std,
                      itemStyle: { color: "#687cac", borderRadius: 3 },
                    },
                  ],
                }}
              />
            </Panel>
            <Panel
              title="局部近似的独立评价"
              subtitle="LIME拟合内分数与独立邻域误差分别报告"
            >
              <div className="diagnostic-list spacious">
                <div>
                  <span>拟合内 R²</span>
                  <b>{result.lime.fit_score.toFixed(4)}</b>
                </div>
                <div>
                  <span>独立加权 MAE</span>
                  <b>{result.lime.independent_weighted_mae.toFixed(4)}</b>
                </div>
                <div>
                  <span>独立加权 R²</span>
                  <b>
                    {result.lime.independent_weighted_r2?.toFixed(4) ??
                      "不适用"}
                  </b>
                </div>
                <div>
                  <span>参考数据距离</span>
                  <b>{result.diagnostics.reference_distance.toFixed(4)}</b>
                </div>
              </div>
              <Alert
                type="info"
                message="方法差异需要结合解释目标"
                description={result.lime.comparison_note}
              />
              <p className="muted">
                范围外字段：
                {result.diagnostics.outside_observed_range.join("、") || "无"}。
              </p>
              {result.diagnostics.reason_codes.map((code) => (
                <Tag color="gold" key={code}>
                  {code}
                </Tag>
              ))}
            </Panel>
          </div>
          {result.native.kind === "attention" && (
            <Panel
              title="TabNet 真实注意力"
              subtitle="每个决策步骤使用的特征选择掩码"
            >
              <NativeView result={result} />
            </Panel>
          )}
          <Panel title="诊断证据绑定">
            <Space wrap>
              <Fingerprint value={evidence!.checksum} label="证据指纹" />
              <Tag>模型 {short(result.model_id)}</Tag>
              <Tag>正类概率空间</Tag>
              <Tag>重复 {result.diagnostics.repeats} 次</Tag>
            </Space>
          </Panel>
        </>
      )}
    </>
  );
}

interface Trace {
  input_integrity: boolean;
  predictions: Array<{
    id: string;
    model_id: string;
    integrity: boolean;
    snapshot: Prediction["snapshot"];
  }>;
  evidence: Array<{ id: string; integrity: boolean; kind: string }>;
  events: Array<{
    id: string;
    kind: string;
    created_at: string;
    data: Record<string, unknown>;
  }>;
}
export function ReviewCenter() {
  const { user } = useWorkspace(),
    active = useCaseWorkspace(),
    qc = useQueryClient(),
    navigate = useNavigate(),
    { message } = App.useApp();
  const [decision, setDecision] = useState("reviewed"),
    [comment, setComment] = useState(""),
    [busy, setBusy] = useState(false);
  const trace = useQuery({
    queryKey: ["trace", active.caseId],
    queryFn: () => api<Trace>("/cases/" + active.caseId + "/trace"),
    enabled: !!active.caseId,
  });
  const detail = active.detail.data,
    prediction = detail?.predictions[0],
    integrity =
      trace.data?.input_integrity &&
      trace.data.predictions.every((p) => p.integrity) &&
      trace.data.evidence.every((e) => e.integrity);
  async function submit() {
    if (!detail || !prediction) return;
    setBusy(true);
    try {
      await post("/cases/" + detail.id + "/reviews", {
        prediction_id: prediction.id,
        decision,
        comment,
        expected_revision: detail.revision,
      });
      setComment("");
      await qc.invalidateQueries({ queryKey: ["case", detail.id] });
      await qc.invalidateQueries({ queryKey: ["cases"] });
      await qc.invalidateQueries({ queryKey: ["trace", detail.id] });
      message.success("复核意见已追加保存");
    } catch (e) {
      message.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function replay() {
    if (!detail || !prediction) return;
    try {
      const result = await post<{ matches: boolean }>(
        "/cases/" + detail.id + "/replay",
        { prediction_id: prediction.id },
      );
      message.success(
        result.matches
          ? "冻结模型重新推理与原快照一致"
          : "回放已完成，请查看差异",
      );
      await qc.invalidateQueries({ queryKey: ["trace", detail.id] });
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <>
      <PageTitle
        eyebrow="REVIEW & EVIDENCE"
        title="复核与证据回放"
        description="让判断、依据和人的意见，成为可以追溯的完整记录。"
        actions={
          prediction && (
            <Button
              icon={<RotateCcw size={16} />}
              disabled={user.role === "auditor"}
              onClick={() => void replay()}
            >
              重新推理核对
            </Button>
          )
        }
      />
      <Panel
        title="案例队列"
        subtitle="人工意见独立记录，不直接写成真实结果标签"
      >
        <Table
          rowKey="id"
          dataSource={active.cases}
          size="middle"
          pagination={{ pageSize: 5 }}
          scroll={{ x: 620 }}
          onRow={(c) => ({
            onClick: () => active.choose(c.id),
            className: c.id === active.caseId ? "selected-row" : "",
          })}
          columns={[
            {
              title: "案例",
              dataIndex: "title",
              render: (v: string, c: Case) => (
                <button
                  className="table-link"
                  onClick={() => active.choose(c.id)}
                >
                  {v}
                </button>
              ),
            },
            {
              title: "状态",
              dataIndex: "state",
              render: (v: string) => <StateTag state={v} />,
            },
            {
              title: "输入版本",
              dataIndex: "input_hash",
              render: (v: string) => <code>{short(v)}</code>,
            },
            {
              title: "复核优先级",
              defaultSortOrder: "descend",
              sorter: (a: Case, b: Case) =>
                (a.review_priority?.score ?? -1) -
                (b.review_priority?.score ?? -1),
              render: (_: unknown, c: Case) =>
                c.review_priority ? (
                  <span
                    title={`策略 ${c.review_priority.policy_id}；相对排序分数，不是错误概率`}
                  >
                    <b>{c.review_priority.score.toFixed(3)}</b>
                    <small className="block muted">
                      策略 {short(c.review_priority.policy_id)}
                    </small>
                  </span>
                ) : (
                  <span className="muted">尚无策略评分</span>
                ),
            },
            { title: "创建时间", dataIndex: "created_at", render: date },
            {
              title: "分析",
              render: (_: unknown, c: Case) => (
                <Button
                  type="link"
                  onClick={(e) => {
                    e.stopPropagation();
                    navigate("/analysis?case=" + c.id);
                  }}
                >
                  查看解释
                </Button>
              ),
            },
          ]}
        />
      </Panel>
      {detail && (
        <div className="columns-main">
          <Panel
            title="决策证据链"
            subtitle={detail.title}
            extra={
              <Tag color={integrity ? "green" : "default"}>
                {integrity ? "快照完整性已核对" : "等待核对"}
              </Tag>
            }
          >
            {trace.error ? (
              <ErrorView error={trace.error} />
            ) : trace.isPending ? (
              <Loading />
            ) : (
              <>
                <div className="pipeline-flow">
                  {prediction?.snapshot.pipeline.map((node, i) => (
                    <div className="pipeline-stage" key={node.stage}>
                      <span>{String(i + 1).padStart(2, "0")}</span>
                      <b>{node.stage}</b>
                      <small>
                        {typeof node.value === "number"
                          ? node.value.toFixed(4)
                          : Array.isArray(node.value)
                            ? node.value.join(" · ") || "无额外提示"
                            : String(node.value)}
                      </small>
                    </div>
                  ))}
                </div>
                <div className="event-timeline">
                  {trace.data?.events.map((event) => (
                    <div className="event" key={event.id}>
                      <i />
                      <div>
                        <b>
                          {(
                            {
                              "case.created": "案例创建",
                              "prediction.completed": "预测快照已保存",
                              "explanation.completed": "解释证据已保存",
                              "counterfactual.completed": "条件对照已完成",
                              "review.saved": "人工复核已记录",
                              "case.exported": "证据包已导出",
                              "replay.checked": "冻结模型重新推理已核对",
                            } as Record<string, string>
                          )[event.kind] || event.kind}
                        </b>
                        <small>{date(event.created_at)}</small>
                        <details>
                          <summary>版本与关联记录</summary>
                          <pre>{JSON.stringify(event.data, null, 2)}</pre>
                        </details>
                      </div>
                    </div>
                  ))}
                </div>
              </>
            )}
          </Panel>
          <div>
            <Panel title="人工复核" subtitle="意见关联当前最新预测及案例版本">
              {prediction ? (
                <>
                  <div className="review-summary">
                    <span>{prediction.snapshot.model_name}</span>
                    <b>{pct(prediction.snapshot.probability)}</b>
                  </div>
                  <div className="form-row">
                    <label>处理状态</label>
                    <Select
                      aria-label="处理状态"
                      style={{ width: "100%" }}
                      disabled={user.role === "auditor"}
                      value={decision}
                      onChange={setDecision}
                      options={[
                        { value: "reviewed", label: "已复核" },
                        { value: "needs_information", label: "需要补充信息" },
                        { value: "archived", label: "归档" },
                      ]}
                    />
                  </div>
                  <div className="form-row">
                    <label>复核依据</label>
                    <Input.TextArea
                      aria-label="复核依据"
                      disabled={user.role === "auditor"}
                      rows={5}
                      value={comment}
                      onChange={(e) => setComment(e.target.value)}
                      maxLength={4000}
                      placeholder="记录你核对的因素、解释疑点与处理理由"
                      showCount
                    />
                  </div>
                  <Button
                    type="primary"
                    block
                    loading={busy}
                    disabled={
                      comment.trim().length < 2 || user.role === "auditor"
                    }
                    onClick={() => void submit()}
                  >
                    保存复核意见
                  </Button>
                  <p className="muted tiny">
                    版本冲突会要求刷新；已有意见保留为追加记录。
                  </p>
                </>
              ) : (
                <NoData
                  title="请先完成预测"
                  description="复核需要关联具体的预测快照。"
                />
              )}
            </Panel>
            <Panel title="历史复核意见">
              {detail.reviews.length ? (
                detail.reviews.map((r) => (
                  <div className="review-record" key={r.id}>
                    <div className="inline between">
                      <StateTag state={r.decision} />
                      <small>{date(r.created_at)}</small>
                    </div>
                    <p>{r.comment}</p>
                    <small className="muted">
                      预测 {short(r.prediction_id)}
                    </small>
                  </div>
                ))
              ) : (
                <p className="muted">当前尚无人工复核意见。</p>
              )}
            </Panel>
          </div>
        </div>
      )}
    </>
  );
}

export function Experiments() {
  const { user, dataset, models } = useWorkspace(),
    active = useCaseWorkspace(),
    qc = useQueryClient(),
    { message } = App.useApp();
  const [suite, setSuite] = useState("explanation"),
    [profile, setProfile] = useState("development"),
    [limit, setLimit] = useState(12),
    [modelId, setModelId] = useState(""),
    [confirm, setConfirm] = useState(false),
    [studyId, setStudyId] = useState("mingjian-2026-v1"),
    [budgetRegime, setBudgetRegime] = useState("equal_calls"),
    [job, setJob] = useState(""),
    [exportJob, setExportJob] = useState("");
  const available = models.filter((m) => m.dataset_id === dataset?.id);
  const runs = useQuery({
    queryKey: ["experiments"],
    queryFn: () => api<Experiment[]>("/experiments"),
  });
  useEffect(() => {
    if (!available.some((m) => m.id === modelId))
      setModelId(available.find((m) => m.active)?.id || available[0]?.id || "");
  }, [dataset?.id, models]);
  async function run() {
    try {
      const task = await post<Job>("/experiments", {
        model_id: modelId,
        suite,
        profile,
        limit,
        confirm_protocol: confirm,
        study_id: studyId || null,
        budget_regime: budgetRegime,
      });
      setJob(task.id);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  return (
    <>
      <PageTitle
        eyebrow="REPRODUCIBLE RESEARCH"
        title="实验与证据导出"
        description="让每个结论对应真实运行、明确分母与可再次生成的数据。"
      />
      <div className="columns-main">
        <Panel
          title="创建验证实验"
          subtitle="开发验证与封存最终评估采用不同设置"
        >
          <div className="experiment-form">
            <div className="form-row">
              <label>模型版本</label>
              <Select
                aria-label="实验模型版本"
                style={{ width: "100%" }}
                value={modelId || undefined}
                onChange={setModelId}
                options={available.map((m) => ({
                  value: m.id,
                  label: m.name + " · " + short(m.id),
                }))}
              />
            </div>
            <div className="form-row">
              <label>实验类型</label>
              <Select
                aria-label="实验类型"
                style={{ width: "100%" }}
                value={suite}
                onChange={setSuite}
                options={[
                  { value: "explanation", label: "解释正确性与重复稳定性" },
                  { value: "counterfactual", label: "反事实强基线与消融" },
                  { value: "review", label: "解释增强复核排序" },
                  { value: "attention", label: "TabNet注意力扰动诊断" },
                  {
                    value: "final_evaluation",
                    label: "协议冻结后的最终预测评估",
                  },
                ]}
              />
            </div>
            <div className="form-row">
              <label>运行配置</label>
              <Select
                aria-label="实验运行配置"
                style={{ width: "100%" }}
                value={profile}
                onChange={(v) => {
                  setProfile(v);
                  setLimit(v === "research" ? 1000 : 12);
                }}
                options={[
                  { value: "development", label: "开发验证：检查流程与算法" },
                  { value: "research", label: "正式研究：按协议扩大评估" },
                ]}
              />
            </div>
            <div className="form-row">
              <label>评估案例数</label>
              <InputNumber
                aria-label="评估案例数"
                min={1}
                max={10000}
                value={limit}
                onChange={(v) => setLimit(v ?? 12)}
                style={{ width: "100%" }}
              />
            </div>
            {suite === "counterfactual" && (
              <div className="form-row">
                <label>反事实预算对照</label>
                <Select
                  aria-label="反事实预算对照"
                  value={budgetRegime}
                  onChange={setBudgetRegime}
                  options={[
                    { value: "equal_calls", label: "相同生成调用上限" },
                    { value: "equal_time", label: "相同生成时间上限" },
                  ]}
                />
              </div>
            )}
          </div>
          {(suite === "final_evaluation" || profile === "research") && (
            <div className="protocol-check">
              <div className="form-row">
                <label>冻结研究编号</label>
                <Input
                  aria-label="冻结研究编号"
                  value={studyId}
                  onChange={(e) => setStudyId(e.target.value)}
                />
              </div>
              <Checkbox
                checked={confirm}
                onChange={(e) => setConfirm(e.target.checked)}
              >
                确认模型与实验协议已冻结，此次正式评估将使用封存测试分区并记录开放状态。
              </Checkbox>
            </div>
          )}
          <Button
            type="primary"
            icon={<Play size={16} />}
            disabled={
              !modelId ||
              user.role !== "admin" ||
              ((suite === "final_evaluation" || profile === "research") &&
                (!confirm || !studyId))
            }
            onClick={() => void run()}
          >
            运行验证实验
          </Button>
          {job && (
            <JobProgress
              id={job}
              onDone={() =>
                void qc.invalidateQueries({ queryKey: ["experiments"] })
              }
            />
          )}
        </Panel>
        <Panel title="可交付证据" subtitle="支撑报告与答辩的原始结果">
          <ul className="evidence-checklist">
            <li>
              <CheckCircle2 size={17} />
              真实数据与分区清单
            </li>
            <li>
              <CheckCircle2 size={17} />
              逐样本预测与模型版本
            </li>
            <li>
              <CheckCircle2 size={17} />
              解释与反事实完整明细
            </li>
            <li>
              <CheckCircle2 size={17} />
              失败、耗时与预算记录
            </li>
            <li>
              <CheckCircle2 size={17} />
              可复现图表与产物哈希
            </li>
          </ul>
          <p className="muted tiny">
            以上是产物类型；是否已经生成，请以对应实验与导出结果为准。
          </p>
          <Select
            aria-label="选择要导出的案例"
            style={{ width: "100%", marginBottom: 12 }}
            placeholder="选择要导出的案例"
            value={active.caseId || undefined}
            onChange={active.choose}
            options={active.cases.map((c) => ({ value: c.id, label: c.title }))}
          />
          <Button
            block
            icon={<Download size={16} />}
            disabled={!active.caseId || user.role === "auditor"}
            onClick={() =>
              post<Job>("/exports", { case_id: active.caseId })
                .then((j) => setExportJob(j.id))
                .catch((e) => message.error(e.message))
            }
          >
            生成案例证据包
          </Button>
          {exportJob && (
            <>
              <JobProgress id={exportJob} />
              <Button
                type="link"
                href={"/api/v1/exports/" + exportJob + "/download"}
              >
                下载已完成的导出包
              </Button>
            </>
          )}
        </Panel>
      </div>
      <ReviewPolicies
        modelIds={available.map((m) => m.id)}
        canPublish={user.role === "admin"}
      />
      <Panel
        title="真实运行记录"
        subtitle="每个训练或实验运行保留配置、结果与验证边界"
        extra={
          <Button
            icon={<RefreshCw size={14} />}
            onClick={() => void runs.refetch()}
          >
            刷新
          </Button>
        }
      >
        <Table
          rowKey="id"
          dataSource={runs.data?.filter(
            (e) => !dataset || e.dataset_id === dataset.id,
          )}
          loading={runs.isPending}
          pagination={{ pageSize: 8 }}
          scroll={{ x: 800 }}
          expandable={{
            expandedRowRender: (record) => (
              <>
                <p className="muted">
                  以下为本次运行的结构化结果，当前状态：{record.status}。
                </p>
                <ExperimentResults record={record} />
                <details>
                  <summary>查看完整配置与结构化结果</summary>
                  <pre className="result-json">
                    {JSON.stringify(record.summary, null, 2)}
                  </pre>
                </details>
                {!isStaticDemo() && (
                  <Button
                    href={(originalRuns.has(record.id)?"http://127.0.0.1:8181":"")+"/api/v1/experiments/" + record.id + "/download"}
                    icon={<Download size={15} />}
                  >
                    {originalRuns.has(record.id)?"从原版下载证据（需登录 8181）":"下载运行证据"}
                  </Button>
                )}
              </>
            ),
          }}
          columns={[
            {
              title: "实验",
              dataIndex: "kind",
              render: (v: string, e: Experiment) => (
                <div>
                  <b>
                    {(
                      {
                        training: "模型训练",
                        explanation: "解释审计",
                        counterfactual: "反事实对照",
                        review: "复核排序",
                        attention: "注意力诊断",
                        final_evaluation: "最终评估",
                      } as Record<string, string>
                    )[v] || v}
                  </b>
                  <small className="block muted">{short(e.id)}</small>
                </div>
              ),
            },
            {
              title: "状态",
              dataIndex: "status",
              render: (v: string) => (
                <Tag color={v === "completed" ? "green" : "default"}>
                  {v === "completed" ? "已完成" : v}
                </Tag>
              ),
            },
            {
              title: "配置",
              render: (_: unknown, e: Experiment) =>
                String(e.summary.profile || "—"),
            },
            { title: "记录时间", dataIndex: "created_at", render: date },
          ]}
        />
      </Panel>
    </>
  );
}
