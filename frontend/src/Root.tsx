import { useState } from "react";

import App from "./App";
import StaffPortal from "./StaffPortal";

type View = "door" | "staff";

const VIEWS: { id: View; label: string }[] = [
  { id: "door", label: "Door Demo" },
  { id: "staff", label: "Staff Portal" },
];

export default function Root() {
  const [view, setView] = useState<View>("door");

  // both views stay mounted so the demo wallets and the staff session survive a switch
  return (
    <>
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <h1>Campus Lab Access</h1>
            <span className="tag">Capstone prototype</span>
          </div>
          <nav aria-label="screens">
            {VIEWS.map((v) => (
              <button
                key={v.id}
                type="button"
                className={view === v.id ? "nav active" : "nav"}
                aria-current={view === v.id ? "page" : undefined}
                aria-pressed={view === v.id}
                onClick={() => setView(v.id)}
              >
                {v.label}
              </button>
            ))}
          </nav>
        </div>
      </header>
      <div data-view="door" hidden={view !== "door"}><App visible={view === "door"} /></div>
      <div data-view="staff" hidden={view !== "staff"}><StaffPortal /></div>
    </>
  );
}
