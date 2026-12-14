// The KAVACH web app: a public landing page at "#/" and the owner's console under "#/app/...", both fed by one live
// connection to the server (events and polls), so every page shows the same numbers.
import { Activity } from "./console/Activity";
import { Alerts } from "./console/Alerts";
import { Check } from "./console/Check";
import { Bots } from "./console/Bots";
import { Guardrails } from "./console/Guardrails";
import { Impact } from "./console/Impact";
import { Markets } from "./console/Markets";
import { OrderTicket } from "./console/OrderTicket";
import { Overview } from "./console/Overview";
import { Portfolio } from "./console/Portfolio";
import { Shell } from "./console/Shell";
import { Simulations } from "./console/Simulations";
import { System } from "./console/System";
import { Guard } from "./components/Guard";
import { Landing } from "./landing/Landing";
import { LiveProvider } from "./live";
import { useRoute } from "./router";

const PAGES: Record<string, () => React.ReactNode> = {
  "/app/check": () => <Check />,
  "/app/impact": () => <Impact />,
  "/app/overview": () => <Overview />,
  "/app/activity": () => <Activity />,
  "/app/portfolio": () => <Portfolio />,
  "/app/markets": () => <Markets />,
  "/app/bots": () => <Bots />,
  "/app/guardrails": () => <Guardrails />,
  "/app/alerts": () => <Alerts />,
  "/app/simulations": () => <Simulations />,
  "/app/system": () => <System />,
};

function Routes() {
  const path = useRoute();
  if (!path.startsWith("/app")) return <Landing />;
  const page = PAGES[path] ? path : "/app/overview";
  return (
    <>
      <Shell path={page}>
        <Guard name={page.replace("/app/", "")} key={page}>
          {PAGES[page]()}
        </Guard>
      </Shell>
      <OrderTicket />
    </>
  );
}

export default function App() {
  return (
    <LiveProvider>
      <Routes />
    </LiveProvider>
  );
}
