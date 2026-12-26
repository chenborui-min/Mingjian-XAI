import { createContext, useContext, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  NavLink,
  Navigate,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from "react-router-dom";
import {
  App,
  Avatar,
  Badge,
  Button,
  Drawer,
  Form,
  Input,
  Modal,
  Select,
  Tag,
} from "antd";
import {
  Activity,
  ArrowRight,
  ArrowUpRight,
  Beaker,
  Boxes,
  ChevronDown,
  Database,
  FileDown,
  FlaskConical,
  GitBranch,
  LayoutDashboard,
  LogOut,
  Search,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import { api, post, terminal } from "./api";
import { isStaticDemo } from "./staticApi";
import { ErrorView, JobProgress, Loading } from "./components";
import type { Case, Dataset, Job, Model, User } from "./types";
import { Dashboard, DataCenter } from "./pages/overview";
import { Analysis } from "./pages/analysis";
import {
  CounterfactualLab,
  Diagnosis,
  Models,
  ReviewCenter,
  Experiments,
} from "./pages/research";

interface Workspace {
  user: User;
  datasets: Dataset[];
  dataset?: Dataset;
  datasetId: string;
  selectDataset: (id: string) => void;
  models: Model[];
}
const WorkspaceContext = createContext<Workspace | null>(null);
export function useWorkspace() {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("Workspace unavailable");
  return value;
}
const navigation = [
  ["/", "工作台", LayoutDashboard],
  ["/data", "数据中心", Database],
  ["/analysis", "案例分析", Activity],
  ["/counterfactual", "条件对照", GitBranch],
  ["/models", "模型与解释", Boxes],
  ["/diagnosis", "解释诊断", FlaskConical],
  ["/reviews", "复核与回放", ShieldCheck],
  ["/experiments", "实验与导出", FileDown],
] as const;

function Login() {
  const [busy, setBusy] = useState(false),
    qc = useQueryClient(),
    { message } = App.useApp();
  return (
    <main className="login-screen">
      <section className="login-story">
        <div className="brand light">
          <span className="brand-mark">
            <GitBranch size={22} />
          </span>
          <span>
            明鉴 <b>XAI</b>
          </span>
        </div>
        <span className="eyebrow light">EXPLAINABLE DECISION INTELLIGENCE</span>
        <h1>
          让每一次判断，
          <br />
          都有证据可循。
        </h1>
        <p>
          连接模型、解释与人的判断。
          <br />
          在理解依据之后，作出有记录的决策。
        </p>
        <div className="evidence-orbit">
          <div className="orbit-line" />
          <span className="orbit-node node-a">
            <Database size={22} />
            真实数据
          </span>
          <span className="orbit-node node-b">
            <Boxes size={22} />
            模型判断
          </span>
          <span className="orbit-node node-c">
            <GitBranch size={22} />
            解释证据
          </span>
          <span className="orbit-node node-d">
            <ShieldCheck size={22} />
            人工复核
          </span>
          <div className="orbit-center">
            <Sparkles size={32} />
            <strong>明鉴</strong>
            <small>EVIDENCE FIRST</small>
          </div>
        </div>
        <small className="login-foot">可追溯 · 可对照 · 可复现</small>
      </section>
      <section className="login-form">
        <Tag bordered={false} color="cyan">
          决策分析工作空间
        </Tag>
        <h2>欢迎回到明鉴</h2>
        <p>登录以继续你的分析与复核工作。</p>
        <Form
          layout="vertical"
          onFinish={async (values) => {
            setBusy(true);
            try {
              await post("/auth/login", values);
              await qc.invalidateQueries({ queryKey: ["session"] });
            } catch (e) {
              message.error((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <Form.Item
            name="username"
            label="账号"
            rules={[{ required: true, message: "请输入账号" }]}
          >
            <Input
              autoComplete="username"
              size="large"
              placeholder="请输入账号"
            />
          </Form.Item>
          <Form.Item
            name="password"
            label="密码"
            rules={[{ required: true, message: "请输入密码" }]}
          >
            <Input.Password
              autoComplete="current-password"
              size="large"
              placeholder="请输入密码"
            />
          </Form.Item>
          <Button
            type="primary"
            size="large"
            htmlType="submit"
            loading={busy}
            block
          >
            进入工作台 <ArrowRight size={17} />
          </Button>
        </Form>
        <div className="login-help">
          <ShieldCheck size={17} />
          <span>
            首次启动生成的账号信息位于项目本地
            <br />
            <code>.runtime/credentials.json</code>
          </span>
        </div>
        <small>历史公开数据研究系统 · 明鉴 XAI 0.1</small>
      </section>
    </main>
  );
}

export function Workbench() {
  const session = useQuery({
    queryKey: ["session"],
    queryFn: () => api<User>("/auth/session"),
    retry: false,
  });
  if (session.isPending)
    return (
      <div className="app-boot">
        <Loading />
      </div>
    );
  if (session.error) {
    if ("status" in session.error && session.error.status === 401)
      return <Login />;
    return (
      <div className="app-boot">
        <ErrorView error={session.error} retry={() => void session.refetch()} />
      </div>
    );
  }
  return <Shell user={session.data} />;
}

function Shell({ user }: { user: User }) {
  const qc = useQueryClient(),
    navigate = useNavigate(),
    location = useLocation(),
    { message } = App.useApp();
  const datasets = useQuery({
    queryKey: ["datasets"],
    queryFn: () => api<Dataset[]>("/datasets"),
  });
  const models = useQuery({
    queryKey: ["models"],
    queryFn: () => api<Model[]>("/models"),
  });
  const jobs = useQuery({
    queryKey: ["jobs"],
    queryFn: () => api<Job[]>("/jobs"),
    refetchInterval: 5000,
  });
  const cases = useQuery({
    queryKey: ["cases"],
    queryFn: () => api<Case[]>("/cases"),
  });
  const [selected, setSelected] = useState(
      localStorage.getItem("mingjian.dataset") || "",
    ),
    [tasksOpen, setTasksOpen] = useState(false),
    [searchOpen, setSearchOpen] = useState(false);
  const data = datasets.data || [],
    dataset = data.find((d) => d.id === selected) || data[0];
  const activeJobs = jobs.data?.filter((j) => !terminal(j.state)).length || 0;
  const current = navigation.find((n) => n[0] === location.pathname);
  function selectDataset(id: string) {
    setSelected(id);
    localStorage.setItem("mingjian.dataset", id);
  }
  function chooseDataset(id: string) {
    selectDataset(id);
    const search = new URLSearchParams(location.search);
    if (search.has("case")) {
      search.delete("case");
      navigate(
        { pathname: location.pathname, search: search.toString() },
        { replace: true },
      );
    }
  }
  return (
    <WorkspaceContext.Provider
      value={{
        user,
        datasets: data,
        dataset,
        datasetId: dataset?.id || "",
        selectDataset,
        models: models.data || [],
      }}
    >
      <div className="app-shell">
        <aside className="sidebar">
          <NavLink to="/" className="brand">
            <span className="brand-mark">
              <GitBranch size={21} />
            </span>
            <span>
              明鉴 <b>XAI</b>
              <small>DECISION WORKSPACE</small>
            </span>
          </NavLink>
          <div className="workspace-switch">
            <span className="workspace-avatar">
              <Beaker size={18} />
            </span>
            <span>
              <b>决策分析研究空间</b>
              <small>课程项目 · 完整证据记录</small>
            </span>
            <ChevronDown size={14} />
          </div>
          <div className="nav-caption">分析与决策</div>
          <nav>
            {navigation.map(([path, label, Icon]) => (
              <NavLink
                key={path}
                to={path}
                end={path === "/"}
                className={({ isActive }) =>
                  "nav-item" + (isActive ? " active" : "")
                }
              >
                <Icon size={18} />
                <span>{label}</span>
                {path === "/reviews" && <span className="nav-dot" />}
              </NavLink>
            ))}
          </nav>
          <div className="sidebar-note">
            <ShieldCheck size={20} />
            <b>用证据连接每个环节</b>
            <p>
              数据、模型、解释与复核
              <br />
              保留完整版本记录。
            </p>
            <button onClick={() => navigate("/reviews")}>
              查看证据回放 <ArrowUpRight size={14} />
            </button>
          </div>
          <div className="sidebar-user">
            <Avatar style={{ background: "#dbece8", color: "#267c75" }}>
              {user.username[0].toUpperCase()}
            </Avatar>
            <div>
              <b>{user.username}</b>
              <small>
                {isStaticDemo()
                  ? "只读演示账号"
                  : user.role === "admin"
                    ? "模型维护人员"
                    : user.role === "analyst"
                      ? "分析人员"
                      : "只读审阅人员"}
              </small>
            </div>
            {!isStaticDemo() && (
              <Button
                type="text"
                aria-label="退出登录"
                icon={<LogOut size={16} />}
                onClick={() =>
                  post("/auth/logout", {})
                    .then(() => {
                      qc.clear();
                      window.location.assign(import.meta.env.BASE_URL);
                    })
                    .catch((e) => message.error(e.message))
                }
              />
            )}
          </div>
        </aside>
        <div className="main-shell">
          <header className="topbar">
            <div className="breadcrumb">
              研究空间 <span>/</span> <b>{current?.[1] || "工作台"}</b>
            </div>
            <div className="topbar-actions">
              <button
                className="search-trigger"
                onClick={() => setSearchOpen(true)}
              >
                <Search size={16} />
                <span>查找案例</span>
                <kbd>↵</kbd>
              </button>
              <Button type="text" onClick={() => setTasksOpen(true)}>
                <Badge count={activeJobs} size="small">
                  <Activity size={18} />
                </Badge>
                <span>任务中心</span>
              </Button>
              <span className="connection">
                <i />
                {isStaticDemo() ? "公开演示版 · 只读" : "本地研究空间"}
              </span>
            </div>
          </header>
          <main className="page-content">
            {isStaticDemo() && (
              <div className="demo-banner" role="status">
                <span>
                  <b>公开演示版 · 只读</b>　数据来自「明鉴 XAI」课程项目的真实实验产物；
                  新建案例、运行预测、提交复核与导出请在本地完整版体验。
                </span>
                <a
                  href="https://github.com/chenborui-min/Mingjian-XAI"
                  target="_blank"
                  rel="noreferrer"
                >
                  GitHub 仓库 ↗
                </a>
              </div>
            )}
            <div className="dataset-strip">
              <span>当前数据版本</span>
              <Select
                aria-label="当前数据版本"
                value={dataset?.id}
                onChange={chooseDataset}
                options={data.map((d) => ({ value: d.id, label: d.name }))}
                placeholder="尚未登记数据"
                bordered={false}
                style={{ minWidth: 240 }}
              />
              {dataset && (
                <Tag bordered={false}>
                  {dataset.task === "credit"
                    ? "信用风险主场景"
                    : "独立方法基准"}
                </Tag>
              )}
            </div>
            <Routes>
              <Route path="/" element={<Dashboard />} />
              <Route path="/data" element={<DataCenter />} />
              <Route path="/analysis" element={<Analysis />} />
              <Route path="/counterfactual" element={<CounterfactualLab />} />
              <Route path="/models" element={<Models />} />
              <Route path="/diagnosis" element={<Diagnosis />} />
              <Route path="/reviews" element={<ReviewCenter />} />
              <Route path="/experiments" element={<Experiments />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
            <footer className="page-footer">
              <span>明鉴 XAI · 基于证据的决策支持</span>
              <span>历史公开数据研究 · 预测结果保留模型与数据版本</span>
            </footer>
          </main>
        </div>
      </div>
      <Drawer
        title="计算任务"
        open={tasksOpen}
        onClose={() => setTasksOpen(false)}
        width={500}
      >
        {jobs.data?.length ? (
          jobs.data.map((job) => <JobProgress key={job.id} id={job.id} />)
        ) : (
          <p>当前暂无计算任务。</p>
        )}
      </Drawer>
      <Modal
        title="查找案例"
        open={searchOpen}
        onCancel={() => setSearchOpen(false)}
        footer={null}
      >
        <Select
          showSearch
          autoFocus
          placeholder="输入案例名称"
          optionFilterProp="label"
          style={{ width: "100%" }}
          options={(cases.data || []).map((c) => ({
            value: c.id,
            label: c.title,
          }))}
          onChange={(id) => {
            setSearchOpen(false);
            navigate("/analysis?case=" + id);
          }}
        />
      </Modal>
    </WorkspaceContext.Provider>
  );
}
