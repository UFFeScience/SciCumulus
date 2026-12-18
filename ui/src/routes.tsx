import type { RouteObject } from "react-router";
import { Layout } from "./components/Layout";
import { ActivationPage } from "./pages/Activation";
import { ComparePage } from "./pages/Compare";
import { EditorPage, EditorPicker } from "./pages/Editor";
import { ExecutionPage } from "./pages/Execution";
import { ExecutionsPage } from "./pages/Executions";
import { NotFound } from "./pages/NotFound";
import { Overview } from "./pages/Overview";
import { ProvenancePage } from "./pages/Provenance";
import { Relations } from "./pages/Relations";
import { Timeline } from "./pages/Timeline";
import { WorkflowsPage } from "./pages/Workflows";

export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      { path: "/", element: <WorkflowsPage /> },
      { path: "/editor", element: <EditorPicker /> },
      { path: "/editor/:wid", element: <EditorPage /> },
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
      { path: "/provenance", element: <ProvenancePage /> },
      { path: "*", element: <NotFound /> },
    ],
  },
];
