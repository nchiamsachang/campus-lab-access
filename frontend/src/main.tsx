import { Component, StrictMode, type ReactNode } from "react";
import { createRoot } from "react-dom/client";

import App from "./App";
import "./styles.css";

// if anything breaks while rendering, show a locked door instead of a blank page
class LockedOnError extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (this.state.failed) {
      return <p className="banner" role="alert">Something went wrong, the door stays locked. Reload the page.</p>;
    }
    return this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <LockedOnError>
      <App />
    </LockedOnError>
  </StrictMode>,
);
