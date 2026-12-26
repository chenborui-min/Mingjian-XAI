import { useEffect } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Empty,
  Progress,
  Skeleton,
  Tag,
  Typography,
  App,
} from "antd";
import {
  ArrowUpRight,
  CheckCircle2,
  Clock3,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { api, date, post, short, terminal } from "./api";
import type { Job } from "./types";

const states: Record<string, [string, string]> = {
  queued: ["等待计算", "default"],
  running: ["计算中", "processing"],
  succeeded: ["已完成", "success"],
  failed: ["失败", "error"],
  cancelled: ["已取消", "default"],
  timeout: ["超时", "warning"],
  interrupted: ["已中断", "warning"],
  validated: ["已校验", "cyan"],
  ready: ["可分析", "cyan"],
  review_required: ["待复核", "gold"],
  reviewed: ["已复核", "green"],
  archived: ["已归档", "default"],
  needs_information: ["待补充", "orange"],
  candidate: ["候选模型", "default"],
  published: ["已发布", "green"],
};
export const StateTag = ({ state }: { state: string }) => (
  <Tag color={states[state]?.[1] || "default"}>
    {states[state]?.[0] || state}
  </Tag>
);
export function PageTitle({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description: string;
  actions?: React.ReactNode;
}) {
  return (
    <div className="page-heading">
      <div>
        <span className="eyebrow">{eyebrow}</span>
        <h1>{title}</h1>
        <p>{description}</p>
      </div>
      <div className="page-actions">{actions}</div>
    </div>
  );
}
export function Panel({
  title,
  subtitle,
  extra,
  children,
  className = "",
}: {
  title: string;
  subtitle?: string;
  extra?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={"panel " + className}>
      <div className="panel-heading">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        {extra}
      </div>
      {children}
    </section>
  );
}
export function Stat({
  label,
  value,
  note,
  icon,
}: {
  label: string;
  value: React.ReactNode;
  note: string;
  icon: React.ReactNode;
}) {
  return (
    <div className="stat-card">
      <div className="stat-label">
        {label}
        <span>{icon}</span>
      </div>
      <strong>{value}</strong>
      <small>{note}</small>
    </div>
  );
}
export function ErrorView({
  error,
  retry,
}: {
  error: Error;
  retry?: () => void;
}) {
  return (
    <Alert
      type="error"
      showIcon
      message={error.message}
      description="请检查服务状态，或稍后重新加载。"
      action={retry && <Button onClick={retry}>重试</Button>}
    />
  );
}
export function Loading() {
  return (
    <div className="panel">
      <Skeleton active paragraph={{ rows: 5 }} />
    </div>
  );
}
export function NoData({
  title,
  description,
  action,
}: {
  title: string;
  description: string;
  action?: React.ReactNode;
}) {
  return (
    <div className="empty-state">
      <Empty
        description={
          <>
            <strong>{title}</strong>
            <p>{description}</p>
          </>
        }
      />
      {action}
    </div>
  );
}
export function Fingerprint({
  value,
  label = "版本指纹",
}: {
  value: string;
  label?: string;
}) {
  return (
    <span className="fingerprint" title={value}>
      <ShieldCheck size={13} />
      {label}{" "}
      <Typography.Text copyable={{ text: value }} code>
        {short(value)}
      </Typography.Text>
    </span>
  );
}
export function JobProgress({
  id,
  onDone,
}: {
  id: string;
  onDone?: () => void;
}) {
  const qc = useQueryClient(),
    { message } = App.useApp();
  const query = useQuery({
    queryKey: ["job", id],
    queryFn: () => api<Job>("/jobs/" + id),
    refetchInterval: (q) =>
      q.state.data && terminal(q.state.data.state) ? false : 1200,
  });
  const job = query.data;
  useEffect(() => {
    if (job && terminal(job.state)) {
      void qc.invalidateQueries({ queryKey: ["jobs"] });
      onDone?.();
    }
  }, [job?.state, id]); // completion depends only on terminal transition
  if (query.error) return <ErrorView error={query.error} />;
  if (!job) return <Progress percent={0} status="active" />;
  return (
    <div className="job-progress">
      <div className="inline between">
        <span className="inline">
          {job.state === "running" ? (
            <Loader2 className="spin" size={16} />
          ) : job.state === "succeeded" ? (
            <CheckCircle2 size={16} />
          ) : (
            <Clock3 size={16} />
          )}
          <b>{job.stage}</b>
        </span>
        <StateTag state={job.state} />
      </div>
      <Progress
        percent={Math.round(job.progress * 100)}
        size="small"
        status={
          job.state === "failed"
            ? "exception"
            : job.state === "succeeded"
              ? "success"
              : "active"
        }
      />
      <div className="inline between">
        <small>
          任务 {short(job.id)} · {date(job.created_at)}
        </small>
        {!terminal(job.state) && (
          <Button
            size="small"
            onClick={() =>
              post("/jobs/" + id + "/cancel", {})
                .then(() => qc.invalidateQueries({ queryKey: ["job", id] }))
                .catch((e) => message.error(e.message))
            }
          >
            取消任务
          </Button>
        )}
      </div>
      {job.error && <Alert type="error" message={job.error.message} />}
    </div>
  );
}
export function JumpLink({
  children,
  onClick,
}: {
  children: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <button className="jump-link" onClick={onClick}>
      {children}
      <ArrowUpRight size={15} />
    </button>
  );
}
