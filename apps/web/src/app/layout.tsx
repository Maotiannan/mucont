import type { Metadata } from "next";
import { TableHeaderCoordinator } from "@/components/TableHeaderCoordinator";
import "./globals.css";
import "../styles/business-table.css";
import "../styles/business-dialog.css";
import "../styles/workbench-shell.css";
import "../styles/business-settings.css";
import "../styles/business-responsive.css";

import "../styles/mucont.css";

export const metadata: Metadata = {
  title: "MuCont · 业务工作台",
  description: "MuCont 外贸单据与出货管理",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body><TableHeaderCoordinator />{children}</body>
    </html>
  );
}
