import type { RouteObject } from "react-router";
import { Layout } from "./components/Layout";
import { ActivationPage } from "./pages/Activation";
import { ComparePage } from "./pages/Compare";
import { ExecutionPage } from "./pages/Execution";
import { ExecutionsPage } from "./pages/Executions";
import { NotFound } from "./pages/NotFound";
import { Overview } from "./pages/Overview";
import { Relations } from "./pages/Relations";
import { Timeline } from "./pages/Timeline";
import { WorkflowsPage } from "./pages/Workflows";

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { path: "/", element: <WorkflowsPage /> },
      // the editor and the SQL page bring React Flow and CodeMirror: load them when opened
      { path: "/editor", lazy: async () => ({ Component: (await import("./pages/Editor")).EditorPicker }) },
      { path: "/editor/:wid", lazy: async () => ({ Component: (await import("./pages/Editor")).EditorPage }) },
      { path: "/executions", element: <ExecutionsPage /> },
      {
        path: "/w/:wid/e/:eid",
        element: <ExecutionPage />,
        children: [
          { index: true, element: <Overview /> },
          { path: "timeline", element: <Timeline /> },
          { path: "relations", element: <Relations /> },
          { path: "relations/:relation", element: <Relations /> },
        ],
      },
      { path: "/w/:wid/e/:eid/a/:taskid", element: <ActivationPage /> },
      { path: "/compare", element: <ComparePage /> },
      { path: "/provenance", lazy: async () => ({ Component: (await import("./pages/Provenance")).ProvenancePage }) },
      { path: "*", element: <NotFound /> },
    ],
  },
];
