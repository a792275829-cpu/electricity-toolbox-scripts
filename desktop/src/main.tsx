import { Component, useEffect, useState, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { listen } from "@tauri-apps/api/event";
import { message } from "@tauri-apps/plugin-dialog";
import { invoke } from "@tauri-apps/api/core";
import "./style.css";
import { OnlineEnergyPilot } from "./OnlineEnergyPilot";
import { ToolboxApp } from "./toolbox/ToolboxApp";

type HostConfig = {
  fixture: boolean;
  comparison?: boolean;
  replica: boolean;
  dev: boolean;
};

function ApplicationHost() {
  const [error, setError] = useState("");
  const [errorDismissed, setErrorDismissed] = useState(false);
  const [config, setConfig] = useState<HostConfig | null>(null);
  useEffect(() => {
    void invoke<HostConfig>("webview_pilot_config")
      .then((value) =>
        setConfig(value ?? { fixture: false, replica: true, dev: false }),
      )
      .catch(() => setConfig({ fixture: false, replica: true, dev: false }));
    const unlisten = listen<string>("backend-error", ({ payload }) => {
      setError(payload);
      setErrorDismissed(false);
    });
    return () => {
      void unlisten.then((dispose) => dispose());
    };
  }, []);
  useEffect(() => {
    if (!config?.comparison) return;
    const save = (action: string, milliseconds: number) =>
      void invoke("comparison_interaction", { action, milliseconds });
    const record = (action: string, start: number) => {
      requestAnimationFrame((first) => requestAnimationFrame((second) => {
        save(action, performance.now() - start);
        if (action === "scroll") save("scroll_frame", second - first);
      }));
    };
    const click = (event: MouseEvent) => {
      const button = (event.target as Element).closest(
        "#nav-market-report, #nav-online-energy",
      );
      if (button && button.getAttribute("aria-current") !== "page")
        record("switch", performance.now());
    };
    const paste = (event: ClipboardEvent) => {
      if ((event.target as Element).matches("input[data-market-key]") &&
          /[\t\r\n]/.test(event.clipboardData?.getData("text/plain") ?? ""))
        record("paste", performance.now());
    };
    const key = (event: KeyboardEvent) => {
      if (!(event.target as Element).matches("input[data-market-key]")) return;
      if (event.metaKey && event.key.toLowerCase() === "z")
        record("undo", performance.now());
      if (!event.metaKey && ["ArrowDown", "ArrowUp", "Enter"].includes(event.key))
        record("navigate", performance.now());
    };
    const wheel = (event: WheelEvent) => {
      if ((event.target as Element).closest(".inline-log"))
        record("scroll", performance.now());
    };
    window.addEventListener("click", click, true);
    window.addEventListener("paste", paste, true);
    window.addEventListener("keydown", key, true);
    window.addEventListener("wheel", wheel, { capture: true, passive: true });
    return () => {
      window.removeEventListener("click", click, true);
      window.removeEventListener("paste", paste, true);
      window.removeEventListener("keydown", key, true);
      window.removeEventListener("wheel", wheel, true);
    };
  }, [config]);
  if (!config) return null;
  if (!config.replica) return <OnlineEnergyPilot fixture={config.fixture} />;
  return (
    <ToolboxApp
      sample={config.fixture}
      comparison={config.comparison}
      dev={config.dev}
      backendDisconnected={!!error}
      hostError={errorDismissed ? "" : error}
      dismissHostError={() => setErrorDismissed(true)}
    />
  );
}

async function closeFallback() {
  try {
    await invoke("webview_close", { cancel: false });
  } catch (error) {
    await message(String(error), { title: "无法退出", kind: "error" });
  }
}

function RenderFallback({ retry }: { retry: () => void }) {
  useEffect(() => {
    const unlisten = listen("toolbox-close-requested", () => { void closeFallback(); });
    return () => { void unlisten.then((dispose) => dispose()); };
  }, []);
  return (
    <main className="error">
      <p role="alert">界面加载失败。请重新加载界面，或退出后重新启动工具箱。</p>
      <button type="button" onClick={retry}>重新加载界面</button>
      <button type="button" onClick={() => { void closeFallback(); }}>退出工具箱</button>
    </main>
  );
}

class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed
      ? <RenderFallback retry={() => this.setState({ failed: false })} />
      : this.props.children;
  }
}

createRoot(document.getElementById("root")!).render(
  <ErrorBoundary><ApplicationHost /></ErrorBoundary>,
);
