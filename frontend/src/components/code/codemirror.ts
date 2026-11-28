/** CodeMirror 6 setup — imported only via dynamic import (separate chunk). */
import { indentWithTab } from "@codemirror/commands";
import { python } from "@codemirror/lang-python";
import { EditorState } from "@codemirror/state";
import { EditorView, keymap } from "@codemirror/view";
import { basicSetup } from "codemirror";

export interface CreateOptions {
  doc: string;
  readOnly: boolean;
  label?: string;
  onChange: (value: string) => void;
  onRun: () => void;
  onRunAdvance: () => void;
}

const theme = EditorView.theme({
  "&": {
    fontSize: "13px",
    backgroundColor: "var(--code-bg)",
    color: "var(--code-text)",
    borderRadius: "var(--radius-sm)",
  },
  "&.cm-focused": { outline: "2px solid var(--accent)", outlineOffset: "-1px" },
  ".cm-content": { fontFamily: "var(--font-mono)", padding: "8px 0" },
  ".cm-gutters": {
    backgroundColor: "transparent",
    color: "var(--text-dim)",
    border: "none",
    borderTopLeftRadius: "var(--radius-sm)",
  },
  ".cm-activeLine, .cm-activeLineGutter": { backgroundColor: "rgba(112, 45, 255, 0.05)" },
  ".cm-scroller": { lineHeight: "1.55" },
});

export function createEditor(parent: HTMLElement, options: CreateOptions) {
  let applying = false;
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: options.doc,
      extensions: [
        keymap.of([
          { key: "Mod-Enter", run: () => (options.onRun(), true) },
          { key: "Shift-Enter", run: () => (options.onRunAdvance(), true) },
        ]),
        basicSetup,
        keymap.of([indentWithTab]),
        python(),
        theme,
        EditorState.readOnly.of(options.readOnly),
        EditorView.editable.of(!options.readOnly),
        EditorView.contentAttributes.of({ "aria-label": options.label ?? "Python code" }),
        EditorView.updateListener.of((update) => {
          if (update.docChanged && !applying) options.onChange(update.state.doc.toString());
        }),
      ],
    }),
  });
  return {
    setValue(value: string) {
      const current = view.state.doc.toString();
      if (current === value) return;
      applying = true;
      view.dispatch({ changes: { from: 0, to: current.length, insert: value } });
      applying = false;
    },
    destroy() {
      view.destroy();
    },
  };
}
