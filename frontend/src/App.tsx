import AppShell from "./components/AppShell";
import HistoryPage from "./pages/HistoryPage";
import IntakePage from "./pages/IntakePage";
import RunPage from "./pages/RunPage";
import TemplatesPage from "./pages/TemplatesPage";
import { hrefs, useRoute } from "./router";

export default function App() {
  const route = useRoute();
  let page;
  switch (route.name) {
    case "new":
      page = <IntakePage />;
      break;
    case "history":
      page = <HistoryPage />;
      break;
    case "templates":
      page = <TemplatesPage />;
      break;
    case "run":
      page = <RunPage key={route.id} id={route.id} />;
      break;
    default:
      page = (
        <p className="text-slate-700">
          That page does not exist. <a className="text-blue-700 underline" href={hrefs.new}>Start a new request</a>.
        </p>
      );
  }
  return <AppShell route={route}>{page}</AppShell>;
}
