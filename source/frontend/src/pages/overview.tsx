import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { App, Button, Space, Table, Tag, Tabs, Upload } from "antd";
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Boxes,
  Database,
  FileUp,
  GitBranch,
  Plus,
  ShieldCheck,
} from "lucide-react";
import { api, ApiError, date, pct, post, short } from "../api";
import { Chart, palette } from "../chart";
import {
  ErrorView,
  Fingerprint,
  JobProgress,
  JumpLink,
  Loading,
  NoData,
  PageTitle,
  Panel,
  Stat,
  StateTag,
} from "../components";
import { useWorkspace } from "../workbench";
import { DemoGuide, DemoTour } from "../demo-guide";
import { templateUrl } from "../staticApi";
import type { Case, Dataset, Field, Job, Overview } from "../types";

export function Dashboard() {
  const { dataset, models } = useWorkspace(),
    navigate = useNavigate();
  const overview = useQuery({
    queryKey: ["overview"],
    queryFn: () => api<Overview>("/overview"),
    refetchInterval: 6000,
  });
  const cases = useQuery({
    queryKey: ["cases"],
    queryFn: () => api<Case[]>("/cases"),
  });
  if (overview.isPending) return <Loading />;
  if (overview.error) return <ErrorView error={overview.error} />;
  const data = overview.data,
    available = models.filter((m) => m.dataset_id === dataset?.id),
    active = available.find((m) => m.active);
  return (
    <>
      <PageTitle
        eyebrow="DECISION OVERVIEW"
        title="决策分析工作台"
        description="从风险判断到解释证据，每一步都清晰可见。"
        actions={
          <Button
            type="primary"
            icon={<Plus size={16} />}
            onClick={() => navigate("/analysis?new=1")}
          >
            新建分析
          </Button>
        }
      />
      <DemoTour />
      <DemoGuide />
      <section className="overview-hero">
        <div className="hero-copy">
          <span className="eyebrow light">
            <i className="tiny-dot" /> EXPLAIN · COMPARE · REVIEW
          </span>
          <h2>
            理解模型，
            <br />
            也理解判断的依据。
          </h2>
          <p>
            将预测结果、特征贡献与条件对照连接起来，
            <br />
            为每一个需要复核的案例保留完整证据。
          </p>
          <Button onClick={() => navigate("/analysis")}>
            开始案例分析 <ArrowRight size={16} />
          </Button>
        </div>
        <div className="hero-graph">
          <div className="graph-grid" />
          <div className="graph-card graph-source">
            <span>
              <Database size={17} />
              客户记录
            </span>
            <b>数据校验通过</b>
            <small>字段 · 来源 · 时间语义</small>
          </div>
          <div className="graph-card graph-core">
            <span>
              <GitBranch size={18} />
              解释证据
            </span>
            <div className="mini-bars">
              <i />
              <i />
              <i />
              <i />
              <i />
            </div>
            <small>特征贡献 / 条件对照</small>
          </div>
          <div className="graph-card graph-review">
            <ShieldCheck size={22} />
            <div>
              <b>人工复核</b>
              <small>意见与版本记录</small>
            </div>
          </div>
          <span className="graph-caption">
            DATA → MODEL → EVIDENCE → REVIEW
          </span>
        </div>
      </section>
      <div className="stats-grid">
        <Stat
          label="已登记记录"
          value={dataset?.rows.toLocaleString() || "—"}
          note={dataset?.name || "等待准备数据"}
          icon={<Database size={18} />}
        />
        <Stat
          label="全空间分析案例"
          value={data.cases}
          note={`${data.pending_review} 个案例等待复核`}
          icon={<Activity size={18} />}
        />
        <Stat
          label="当前数据模型"
          value={available.length}
          note={active ? `已发布 ${active.name}` : "等待验证并发布模型"}
          icon={<Boxes size={18} />}
        />
        <Stat
          label="已保存证据"
          value={data.evidence ?? "—"}
          note="绑定预测与模型版本"
          icon={<ShieldCheck size={18} />}
        />
      </div>
      <div className="columns-main">
        <Panel
          title="最近分析"
          subtitle="从上次的判断继续，查看已有解释与复核状态"
          extra={
            <JumpLink onClick={() => navigate("/reviews")}>全部案例</JumpLink>
          }
        >
          {cases.data?.length ? (
            <Table
              rowKey="id"
              pagination={false}
              size="middle"
              dataSource={cases.data
                .filter((c) => c.dataset_id === dataset?.id)
                .slice(0, 5)}
              scroll={{ x: 560 }}
              columns={[
                {
                  title: "案例",
                  dataIndex: "title",
                  render: (v: string, c: Case) => (
                    <button
                      className="table-link"
                      onClick={() => navigate("/analysis?case=" + c.id)}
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
                { title: "创建时间", dataIndex: "created_at", render: date },
              ]}
            />
          ) : (
            <NoData
              title="从第一个案例开始"
              description="选择一条记录，运行模型，查看它的解释依据。"
              action={
                <Button onClick={() => navigate("/analysis?new=1")}>
                  创建案例 <ArrowUpRight size={15} />
                </Button>
              }
            />
          )}
        </Panel>
        <Panel title="当前发布模型" subtitle="查看选型结果及其验证边界">
          {active ? (
            <>
              <div className="model-feature">
                <span className="model-icon">
                  <Boxes size={24} />
                </span>
                <div>
                  <h3>{active.name}</h3>
                  <p>
                    种子 {active.manifest.seed} ·{" "}
                    {active.manifest.profile === "research"
                      ? "研究配置"
                      : "开发验证配置"}
                  </p>
                </div>
                <Tag color="green">已发布</Tag>
              </div>
              <div className="score-pair">
                <div>
                  <span>Average Precision</span>
                  <b>{active.manifest.metrics.average_precision.toFixed(3)}</b>
                </div>
                <div>
                  <span>ROC-AUC</span>
                  <b>{active.manifest.metrics.roc_auc.toFixed(3)}</b>
                </div>
              </div>
              <p className="muted tiny">
                {active.manifest.evaluation_note} · n=
                {active.manifest.metrics.n.toLocaleString()}
              </p>
              <Fingerprint value={active.checksum} />
              <Button
                block
                onClick={() => navigate("/models")}
                style={{ marginTop: 20 }}
              >
                查看模型与全局解释 <ArrowRight size={15} />
              </Button>
            </>
          ) : (
            <NoData
              title="尚未发布模型"
              description="在模型中心完成训练和发布前检查。"
              action={
                <Button onClick={() => navigate("/models")}>
                  前往模型中心
                </Button>
              }
            />
          )}
        </Panel>
      </div>
      <div className="columns-equal">
        <Panel
          title="模型对照"
          subtitle="当前数据版本 · 开发策略留出分区（D_gate）"
          extra={<Tag bordered={false}>AP 越高越好</Tag>}
        >
          {available.length ? (
            <Chart
              height={240}
              label="模型开发留出AP对照"
              option={{
                grid: { left: 120, right: 35, top: 15, bottom: 25 },
                xAxis: {
                  type: "value",
                  max: 1,
                  splitLine: { lineStyle: { color: "#edf1f3" } },
                },
                yAxis: {
                  type: "category",
                  data: available.map((m) =>
                    m.family === "ft_transformer" ? "FT-Transformer" : m.name,
                  ),
                  axisLine: { show: false },
                  axisTick: { show: false },
                },
                tooltip: { trigger: "axis" },
                series: [
                  {
                    type: "bar",
                    data: available.map((m, i) => ({
                      value: m.manifest.metrics.average_precision,
                      itemStyle: {
                        color: palette[i % palette.length],
                        borderRadius: [0, 4, 4, 0],
                      },
                    })),
                    barWidth: 18,
                    label: {
                      show: true,
                      position: "right",
                      formatter: ({ value }: { value: number }) =>
                        value.toFixed(3),
                    },
                  },
                ],
              }}
            />
          ) : (
            <NoData
              title="等待真实训练结果"
              description="模型完成训练后，这里将显示同分区的实测对照。"
            />
          )}
        </Panel>
        <Panel
          title="计算动态"
          subtitle="解释、实验与导出任务保留运行状态"
          extra={<Tag>{data.jobs.length} 条近期记录</Tag>}
        >
          {data.jobs.length ? (
            <div className="activity-list">
              {data.jobs.slice(0, 4).map((job) => (
                <div className="activity-item" key={job.id}>
                  <span className={"activity-dot " + job.state} />
                  <div>
                    <b>{job.stage}</b>
                    <small>
                      {short(job.id)} · {date(job.created_at)}
                    </small>
                  </div>
                  <StateTag state={job.state} />
                </div>
              ))}
            </div>
          ) : (
            <NoData
              title="暂无计算任务"
              description="启动解释或实验后，可在这里查看任务动态。"
            />
          )}
        </Panel>
      </div>
    </>
  );
}

export function DataCenter() {
  const [importIssues, setImportIssues] = useState<{
    rows: Array<{
      line: number;
      record: number | null;
      field: string;
      reason: string;
    }>;
    total_errors: number;
    truncated: boolean;
  } | null>(null);
  const { dataset, datasets, user, selectDataset } = useWorkspace(),
    qc = useQueryClient(),
    { message } = App.useApp();
  const [job, setJob] = useState(""),
    [uploading, setUploading] = useState(false),
    [page, setPage] = useState(1);
  const records = useQuery({
    queryKey: ["records", dataset?.id, page],
    queryFn: () =>
      api<{ total: number; items: Array<Record<string, string | number>> }>(
        `/datasets/${dataset!.id}/records?offset=${(page - 1) * 10}&limit=10`,
      ),
    enabled: !!dataset,
  });
  async function prepare(task: string) {
    try {
      const result = await post<Job>("/datasets/downloads", { task });
      setJob(result.id);
    } catch (e) {
      message.error((e as Error).message);
    }
  }
  async function upload(file: File) {
    setUploading(true);
    setImportIssues(null);
    try {
      const form = new FormData();
      form.append("file", file);
      const result = await api<Dataset>("/datasets/imports", {
        method: "POST",
        body: form,
      });
      await qc.invalidateQueries({ queryKey: ["datasets"] });
      selectDataset(result.id);
      message.success("数据已校验并登记到对应版本");
    } catch (e) {
      if (e instanceof ApiError && e.details && typeof e.details === "object") {
        const details = e.details as NonNullable<typeof importIssues>;
        if (Array.isArray(details.rows) && details.rows.length)
          setImportIssues(details);
      }
      message.error((e as Error).message);
    } finally {
      setUploading(false);
    }
  }
  return (
    <>
      <PageTitle
        eyebrow="DATA GOVERNANCE"
        title="数据中心"
        description="明确数据的来源、字段含义与分区边界，让分析从可信的输入开始。"
        actions={
          user.role === "admin" && (
            <Space>
              {dataset?.task === "credit" && (
                <Button href={templateUrl(dataset.id)}>
                  下载字段模板
                </Button>
              )}
              <Upload
                accept=".csv"
                showUploadList={false}
                beforeUpload={(file) => {
                  void upload(file);
                  return false;
                }}
              >
                <Button loading={uploading} icon={<FileUp size={16} />}>
                  导入标准 CSV
                </Button>
              </Upload>
              <Button
                type="primary"
                icon={<Database size={16} />}
                onClick={() =>
                  void prepare(
                    datasets.some((d) => d.task === "credit")
                      ? "bank"
                      : "credit",
                  )
                }
              >
                {datasets.some((d) => d.task === "credit")
                  ? "准备独立基准"
                  : "准备官方数据"}
              </Button>
            </Space>
          )
        }
      />
      {job && (
        <JobProgress
          id={job}
          onDone={() => void qc.invalidateQueries({ queryKey: ["datasets"] })}
        />
      )}
      {importIssues && (
        <Panel
          title="导入校验结果"
          subtitle={`发现 ${importIssues.total_errors} 个字段问题${importIssues.truncated ? "，显示前100项" : ""}；文件行号从1计数，多行引号字段按结束行定位。`}
        >
          <Table
            dataSource={importIssues.rows}
            size="small"
            scroll={{ x: 700 }}
            rowKey={(r) => `${r.line}-${r.field}-${r.reason}`}
            pagination={{ pageSize: 8 }}
            columns={[
              { title: "文件行号", dataIndex: "line", width: 110 },
              {
                title: "数据记录",
                dataIndex: "record",
                width: 110,
                render: (v) => v ?? "表头",
              },
              { title: "字段", dataIndex: "field", width: 180 },
              { title: "校验问题", dataIndex: "reason" },
            ]}
          />
          <Button onClick={() => setImportIssues(null)}>关闭校验结果</Button>
        </Panel>
      )}
      {!dataset ? (
        <NoData
          title="尚未登记数据"
          description="使用官方数据准备任务，或导入包含标准业务字段和target的CSV。"
        />
      ) : (
        <>
          <div className="data-banner">
            <span className="data-icon">
              <Database size={28} />
            </span>
            <div>
              <h2>{dataset.name}</h2>
              <p>
                {dataset.period} · {dataset.source}
              </p>
              <Fingerprint value={dataset.checksum} label="数据版本" />
            </div>
            {dataset.citation ? (
              <a
                href={dataset.citation}
                target="_blank"
                rel="noreferrer"
                className="jump-link"
              >
                来源与许可 <ArrowUpRight size={15} />
              </a>
            ) : (
              <span className="muted">{dataset.license}</span>
            )}
          </div>
          <div className="stats-grid">
            <Stat
              label="样本记录"
              value={dataset.rows.toLocaleString()}
              note="保留原始文件与内容哈希"
              icon={<Database size={18} />}
            />
            <Stat
              label="进入模型字段"
              value={dataset.features.length}
              note={`${dataset.fields.length} 个原始业务字段`}
              icon={<GitBranch size={18} />}
            />
            <Stat
              label={dataset.positive_label + "比例"}
              value={pct(dataset.positive_rate)}
              note={`${dataset.positive.toLocaleString()} 条目标事件记录`}
              icon={<Activity size={18} />}
            />
            <Stat
              label="最终测试状态"
              value={dataset.test_unsealed ? "已开放" : "已封存"}
              note="正式协议冻结后单独评估"
              icon={<ShieldCheck size={18} />}
            />
          </div>
          <Tabs
            items={[
              {
                key: "schema",
                label: "字段字典",
                children: (
                  <Panel
                    title="业务字段与使用规则"
                    subtitle="历史字段仅用于条件对照；人口属性保留用于聚合审计"
                  >
                    <Table
                      rowKey="key"
                      pagination={{ pageSize: 10 }}
                      dataSource={dataset.fields}
                      scroll={{ x: 560 }}
                      columns={[
                        {
                          title: "字段",
                          dataIndex: "label",
                          render: (v: string, f: Field) => (
                            <div>
                              <b>{v}</b>
                              <small className="block muted mono">
                                {f.key}
                              </small>
                            </div>
                          ),
                        },
                        {
                          title: "类型",
                          dataIndex: "type",
                          render: (v: string) =>
                            v === "category" ? "离散类别" : "数值",
                        },
                        {
                          title: "模型用途",
                          dataIndex: "in_model",
                          render: (v: boolean) => (
                            <Tag color={v ? "cyan" : "default"}>
                              {v ? "参与模型" : "排除 / 审计"}
                            </Tag>
                          ),
                        },
                        {
                          title: "观察范围",
                          render: (_: unknown, f: Field) =>
                            f.type === "category"
                              ? f.values?.join(" · ")
                              : `${f.min?.toLocaleString()} ～ ${f.max?.toLocaleString()} ${f.unit}`,
                        },
                        { title: "字段说明", dataIndex: "meaning" },
                      ]}
                    />
                  </Panel>
                ),
              },
              {
                key: "split",
                label: "数据分区",
                children: (
                  <Panel
                    title="分区与泄漏防护"
                    subtitle="模型拟合、校准、阈值、排序器与最终测试分别使用不同记录"
                  >
                    <Chart
                      label="各分区样本数量"
                      height={320}
                      option={{
                        grid: { left: 95, right: 60, top: 15, bottom: 30 },
                        xAxis: { type: "value" },
                        yAxis: {
                          type: "category",
                          data: Object.keys(dataset.partitions),
                          axisTick: { show: false },
                          axisLine: { show: false },
                        },
                        tooltip: { trigger: "axis" },
                        series: [
                          {
                            type: "bar",
                            barWidth: 22,
                            data: Object.entries(dataset.partitions).map(
                              ([key, v]) => ({
                                value: v.count,
                                itemStyle: {
                                  color:
                                    key === "D_test" ? "#8b94a8" : "#267c75",
                                  borderRadius: [0, 4, 4, 0],
                                },
                              }),
                            ),
                            label: { show: true, position: "right" },
                          },
                        ],
                      }}
                    />
                    <div className="notice-line">
                      <ShieldCheck size={16} />
                      重复记录处理：{String(dataset.audit.duplicate_rows)}{" "}
                      条重复行，{String(dataset.audit.conflicting_label_groups)}{" "}
                      个冲突标签组。分区策略：{String(dataset.audit.strategy)}。
                    </div>
                  </Panel>
                ),
              },
              {
                key: "preview",
                label: "记录预览",
                children: (
                  <Panel
                    title="开发留出记录预览"
                    subtitle="展示D_gate分区；最终测试记录在正式评估前保持封存"
                  >
                    <Table
                      rowKey="row_id"
                      loading={records.isPending}
                      dataSource={records.data?.items}
                      pagination={{
                        current: page,
                        pageSize: 10,
                        total: records.data?.total,
                        onChange: setPage,
                      }}
                      scroll={{ x: 1800 }}
                      columns={[
                        {
                          title: "记录编号",
                          dataIndex: "row_id",
                          fixed: "left" as const,
                          width: 100,
                        },
                        ...dataset.fields.map((f) => ({
                          title: f.label,
                          dataIndex: f.key,
                          width: 140,
                          render: (v: string | number) =>
                            typeof v === "number" ? v.toLocaleString() : v,
                        })),
                      ]}
                    />
                  </Panel>
                ),
              },
            ]}
          />
        </>
      )}
    </>
  );
}
