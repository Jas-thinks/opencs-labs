import { useEffect, useRef, useState } from "react";

/**
 * Python code editor. CodeMirror 6 is loaded lazily (its own chunk) so pages
 * without editors don't pay for it; a plain textarea is shown until it
 * arrives and in environments without layout (tests).
 */
export interface CodeEditorProps {
  value: string;
  onChange: (value: string) => void;
  /** Ctrl/Cmd+Enter. */
  onRun?: () => void;
  /** Shift+Enter: run and move to the next cell. */
  onRunAdvance?: () => void;
  readOnly?: boolean;
  label?: string;
  minHeight?: number;
}

type Loaded = typeof import("./codemirror");

let modulePromise: Promise<Loaded> | null = null;
function loadCodeMirror(): Promise<Loaded> {
  if (!modulePromise) modulePromise = import("./codemirror");
  return modulePromise;
}

const useCodeMirror = typeof navigator !== "undefined" && !/jsdom/i.test(navigator.userAgent);

export function CodeEditor(props: CodeEditorProps) {
  const host = useRef<HTMLDivElement | null>(null);
  const view = useRef<{ setValue: (v: string) => void; destroy: () => void } | null>(null);
  const latest = useRef(props);
  latest.current = props;
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!useCodeMirror) return;
    let cancelled = false;
    loadCodeMirror().then((cm) => {
      if (cancelled || !host.current) return;
      view.current = cm.createEditor(host.current, {
        doc: latest.current.value,
        readOnly: !!latest.current.readOnly,
        label: latest.current.label,
        onChange: (v) => latest.current.onChange(v),
        onRun: () => latest.current.onRun?.(),
        onRunAdvance: () => latest.current.onRunAdvance?.(),
      });
      setReady(true);
    });
    return () => {
      cancelled = true;
      view.current?.destroy();
      view.current = null;
    };
    // The editor is created once; value changes flow through setValue below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [props.readOnly]);

  useEffect(() => {
    view.current?.setValue(props.value);
  }, [props.value, ready]);

  const showFallback = !useCodeMirror || !ready;
  return (
    <>
      <div ref={host} className="code-editor" hidden={showFallback} />
      {showFallback && (
        <textarea
          className="code-textarea"
          aria-label={props.label ?? "Python code"}
          value={props.value}
          readOnly={props.readOnly}
          spellCheck={false}
          style={{ minHeight: props.minHeight ?? 60 }}
          rows={Math.max(2, props.value.split("\n").length)}
          onChange={(event) => props.onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
              event.preventDefault();
              props.onRun?.();
            } else if (event.key === "Enter" && event.shiftKey) {
              event.preventDefault();
              props.onRunAdvance?.();
            } else if (event.key === "Tab" && !props.readOnly) {
              event.preventDefault();
              const el = event.currentTarget;
              const { selectionStart: s, selectionEnd: e } = el;
              const next = `${el.value.slice(0, s)}    ${el.value.slice(e)}`;
              props.onChange(next);
              requestAnimationFrame(() => el.setSelectionRange(s + 4, s + 4));
            }
          }}
        />
      )}
    </>
  );
}
