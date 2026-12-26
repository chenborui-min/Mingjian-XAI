import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "antd";
import { PlayCircle } from "lucide-react";
import { Panel } from "./components";

export const DEMO_CASE_ID = "eb0a5787-4b07-4d13-af58-546174d07091";
export const DEMO_CASE_TITLE = "真实开发案例 · credit · xgboost · 边界复核 #2364";

export const DEMO_STEPS = [
  {
    n: 1,
    title: "选案例",
    desc: "载入一条真实留出记录，查看冻结的模型判断和输入指纹",
    path: "/analysis?case=" + DEMO_CASE_ID,
  },
  {
    n: 2,
    title: "看解释",
    desc: "一句话读懂，再看概率贡献、注意力、LIME 与解释质量诊断",
    path: "/analysis?case=" + DEMO_CASE_ID,
  },
  {
    n: 3,
    title: "条件对照",
    desc: "锁定字段、限制改动数，看条件变化后预测如何移动",
    path: "/counterfactual?case=" + DEMO_CASE_ID,
  },
  {
    n: 4,
    title: "人工复核",
    desc: "核对快照与时间线，写复核意见，用原模型回放校验",
    path: "/reviews?case=" + DEMO_CASE_ID,
  },
  {
    n: 5,
    title: "导出证据",
    desc: "查看可复现实验与证据清单，导出案例证据包",
    path: "/experiments",
  },
];

export function DemoGuide() {
  const navigate = useNavigate();
  return (
    <Panel
      className="demo-guide"
      title="5 步演示路线"
      subtitle="第一次看明鉴？从一条真实案例开始，走完「判断—解释—对照—复核—导出」。"
      extra={
        <Button
          type="primary"
          icon={<PlayCircle size={15} />}
          onClick={() => navigate("/analysis?case=" + DEMO_CASE_ID)}
        >
          一键载入演示案例
        </Button>
      }
    >
      <div className="demo-guide-steps">
        {DEMO_STEPS.map((st) => (
          <button
            key={st.n}
            type="button"
            className="demo-step"
            onClick={() => navigate(st.path)}
          >
            <b>
              <i>{st.n}</i>
              {st.title}
            </b>
            <small>{st.desc}</small>
          </button>
        ))}
      </div>
    </Panel>
  );
}

export function DemoTour() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (localStorage.getItem("mingjian.demoTour") !== "v1") setOpen(true);
  }, []);
  function close(go: boolean) {
    localStorage.setItem("mingjian.demoTour", "v1");
    setOpen(false);
    if (go) navigate("/analysis?case=" + DEMO_CASE_ID);
  }
  if (!open) return null;
  return (
    <div
      className="demo-tour-mask"
      role="dialog"
      aria-modal="true"
      aria-label="明鉴演示引导"
    >
      <div className="demo-tour-card">
        <h3>欢迎使用明鉴 · 5 步走完一条决策证据链</h3>
        <p className="muted">
          明鉴的每个判断都保留数据版本、模型快照、解释证据和复核记录。按下面 5
          步体验一遍，大约 3 分钟。
        </p>
        <div className="demo-guide-steps" style={{ gridTemplateColumns: "1fr" }}>
          {DEMO_STEPS.map((st) => (
            <div key={st.n} className="demo-step" style={{ cursor: "default" }}>
              <b>
                <i>{st.n}</i>
                {st.title}
              </b>
              <small>{st.desc}</small>
            </div>
          ))}
        </div>
        <div
          className="inline"
          style={{ justifyContent: "flex-end", marginTop: 18, gap: 8 }}
        >
          <Button onClick={() => close(false)}>先自己看看</Button>
          <Button type="primary" onClick={() => close(true)}>
            载入演示案例，开始
          </Button>
        </div>
      </div>
    </div>
  );
}
