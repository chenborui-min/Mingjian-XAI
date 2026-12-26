import React from "react";
import ReactDOM from "react-dom/client";
import { App, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter } from "react-router-dom";
import { Workbench } from "./workbench";
import "./style.css";
const BASENAME = import.meta.env.BASE_URL === "/" ? undefined : import.meta.env.BASE_URL.replace(/\/$/, "");
const client = new QueryClient({
  defaultOptions: {
    queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 5000 },
  },
});
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          motion: !window.matchMedia("(prefers-reduced-motion: reduce)")
            .matches,
          colorPrimary: "#267c75",
          colorPrimaryHover: "#1d6963",
          colorPrimaryActive: "#15544f",
          borderRadius: 8,
          fontFamily: 'Inter, "Microsoft YaHei", "PingFang SC", sans-serif',
          colorText: "#223742",
          colorTextSecondary: "#586e78",
          colorTextDescription: "#586e78",
          colorLink: "#246a65",
          colorLinkHover: "#174f4c",
          colorBgLayout: "#f4f6f8",
          colorBorder: "#dce4e8",
          controlHeight: 38,
        },
        components: {
          Button: { primaryShadow: "none" },
          Table: { headerBg: "#f7f9fa", headerColor: "#677883" },
          Menu: { itemBorderRadius: 8 },
        },
      }}
    >
      <App>
        <QueryClientProvider client={client}>
          <BrowserRouter basename={BASENAME}>
            <Workbench />
          </BrowserRouter>
        </QueryClientProvider>
      </App>
    </ConfigProvider>
  </React.StrictMode>,
);
