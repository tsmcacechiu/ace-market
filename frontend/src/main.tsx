import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { RequireAdmin, RequireMember } from "./components/RequireMember";
import { SiteNav } from "./components/SiteNav";
import { AdminUsersPage } from "./pages/AdminUsers";
import { DashboardPage } from "./pages/Dashboard";
import { IndexDetailPage } from "./pages/IndexDetail";
import { MetricDetailPage } from "./pages/MetricDetail";
import { SignalsPage } from "./pages/Signals";
import { StrategyOverviewPage } from "./pages/StrategyOverview";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { staleTime: 5 * 60_000, refetchOnWindowFocus: false } },
});

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <SiteNav />
        <Routes>
          <Route path="/" element={<DashboardPage group="market" />} />
          <Route path="/stocks" element={<DashboardPage group="stock" />} />
          <Route path="/index/:target" element={<IndexDetailPage />} />
          <Route path="/metric/:metricId/:target" element={<MetricDetailPage />} />
          <Route
            path="/strategy"
            element={
              <RequireMember what="策略總覽">
                <StrategyOverviewPage />
              </RequireMember>
            }
          />
          <Route
            path="/signals"
            element={
              <RequireMember what="訊號紀錄">
                <SignalsPage />
              </RequireMember>
            }
          />
          <Route
            path="/admin/users"
            element={
              <RequireAdmin>
                <AdminUsersPage />
              </RequireAdmin>
            }
          />
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
