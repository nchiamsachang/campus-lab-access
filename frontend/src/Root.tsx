import { useState } from "react";

import App from "./App";
import StaffPortal from "./StaffPortal";

type View = "door" | "staff";

export default function Root() {
  const [view, setView] = useState<View>("door");

  // both views stay mounted so the demo wallets survive a switch
  return (
    <>
      <nav className="switch" aria-label="screens">
        <button type="button" className={view === "door" ? "" : "secondary"} aria-pressed={view === "door"} onClick={() => setView("door")}>
          Door demo
        </button>
        <button type="button" className={view === "staff" ? "" : "secondary"} aria-pressed={view === "staff"} onClick={() => setView("staff")}>
          Staff portal
        </button>
      </nav>
      <div data-view="door" hidden={view !== "door"}><App /></div>
      <div data-view="staff" hidden={view !== "staff"}><StaffPortal /></div>
    </>
  );
}
