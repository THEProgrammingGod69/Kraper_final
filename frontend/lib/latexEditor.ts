/**
 * CodeMirror setup for the LaTeX view of a paper: LaTeX highlighting (the
 * legacy stex mode), a dark theme in the app's palette, completion of
 * commands, environments, \cite keys and \ref labels, and the editing actions
 * the toolbar runs (wrap the selection, insert a block).
 */

import { snippetCompletion, type Completion, type CompletionContext, type CompletionResult } from '@codemirror/autocomplete';
import { HighlightStyle, StreamLanguage, syntaxHighlighting } from '@codemirror/language';
import { stex } from '@codemirror/legacy-modes/mode/stex';
import { setDiagnostics, type Diagnostic } from '@codemirror/lint';
import { EditorSelection, type Extension } from '@codemirror/state';
import { EditorView } from '@codemirror/view';
import { tags as t } from '@lezer/highlight';
import type { LatexDiagnostic } from './api';

export const latexLanguage = StreamLanguage.define(stex);

const highlight = HighlightStyle.define([
  { tag: t.tagName, color: '#c0b7e8' },                         // \commands
  { tag: t.keyword, color: '#f0c27b' },                         // \begin \end, math
  { tag: t.atom, color: '#8fe3c0' },                            // environment names
  { tag: t.bracket, color: '#7d7699' },
  { tag: t.comment, color: '#5a5475', fontStyle: 'italic' },
  { tag: t.number, color: '#f2a07b' },
  { tag: t.special(t.variableName), color: '#e9a8f0' },
  { tag: t.invalid, color: '#f2797b', textDecoration: 'underline wavy' },
]);

const theme = EditorView.theme({
  '&': { height: '100%', fontSize: '13px', backgroundColor: '#15131d', color: '#dcd6f5' },
  '.cm-scroller': { fontFamily: 'var(--font-mono), ui-monospace, SFMono-Regular, Menlo, monospace', lineHeight: '1.65' },
  '.cm-content': { caretColor: '#c0b7e8', padding: '10px 0' },
  '.cm-cursor, .cm-dropCursor': { borderLeftColor: '#c0b7e8', borderLeftWidth: '2px' },
  '&.cm-focused': { outline: 'none' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection': { backgroundColor: 'rgba(129,118,175,0.38) !important' },
  '.cm-gutters': { backgroundColor: '#1b1826', color: '#5a5475', border: 'none', borderRight: '1px solid rgba(255,255,255,0.06)' },
  '.cm-activeLineGutter': { backgroundColor: 'rgba(192,183,232,0.08)', color: '#c0b7e8' },
  '.cm-activeLine': { backgroundColor: 'rgba(192,183,232,0.045)' },
  '.cm-matchingBracket': { backgroundColor: 'rgba(143,227,192,0.18)', outline: '1px solid rgba(143,227,192,0.4)' },
  '.cm-searchMatch': { backgroundColor: 'rgba(240,194,123,0.25)' },
  '.cm-searchMatch.cm-searchMatch-selected': { backgroundColor: 'rgba(240,194,123,0.5)' },
  '.cm-foldPlaceholder': { backgroundColor: '#2a2639', border: 'none', color: '#c0b7e8' },
  '.cm-tooltip': { backgroundColor: '#211e2e', border: '1px solid rgba(255,255,255,0.1)', borderRadius: '10px', overflow: 'hidden' },
  '.cm-tooltip-autocomplete > ul > li': { padding: '3px 10px !important' },
  '.cm-tooltip-autocomplete > ul > li[aria-selected]': { backgroundColor: 'rgba(129,118,175,0.45)', color: '#fff' },
  '.cm-completionDetail': { color: '#7d7699', fontStyle: 'normal', marginLeft: '0.8em' },
  '.cm-completionIcon': { opacity: 0.6 },
  '.cm-panels': { backgroundColor: '#1b1826', color: '#dcd6f5' },
  '.cm-panels.cm-panels-top': { borderBottom: '1px solid rgba(255,255,255,0.08)' },
  '.cm-panel.cm-search input, .cm-panel.cm-search button': { fontSize: '12px' },
  '.cm-textfield': { backgroundColor: '#15131d', border: '1px solid rgba(255,255,255,0.12)', borderRadius: '6px', color: '#fff' },
  '.cm-button': { backgroundImage: 'none', backgroundColor: '#2a2639', border: '1px solid rgba(255,255,255,0.1)', borderRadius: '6px', color: '#dcd6f5' },
  '.cm-lint-marker': { width: '0.9em', height: '0.9em' },
  '.cm-diagnostic-error': { borderLeftColor: '#f2797b' },
  '.cm-diagnostic-warning': { borderLeftColor: '#f0c27b' },
  '.cm-lintRange-error': { backgroundImage: 'none', textDecoration: 'underline wavy #f2797b', textUnderlineOffset: '3px' },
  '.cm-lintRange-warning': { backgroundImage: 'none', textDecoration: 'underline wavy rgba(240,194,123,0.7)', textUnderlineOffset: '3px' },
}, { dark: true });

export const latexTheme: Extension = [theme, syntaxHighlighting(highlight)];

// ---------------------------------------------------------------- completion

const COMMANDS: [string, string, string][] = [
  ['\\section', '\\section{${title}}', 'section'],
  ['\\subsection', '\\subsection{${title}}', 'subsection'],
  ['\\subsubsection', '\\subsubsection{${title}}', 'sub-subsection'],
  ['\\paragraph', '\\paragraph{${title}} ', 'run-in heading'],
  ['\\textbf', '\\textbf{${}}', 'bold'],
  ['\\textit', '\\textit{${}}', 'italic'],
  ['\\emph', '\\emph{${}}', 'emphasis'],
  ['\\texttt', '\\texttt{${}}', 'monospace'],
  ['\\cite', '\\cite{${key}}', 'citation'],
  ['\\ref', '\\ref{${label}}', 'figure/table number'],
  ['\\label', '\\label{${label}}', 'label'],
  ['\\url', '\\url{${}}', 'link'],
  ['\\footnote', '\\footnote{${}}', 'footnote'],
  ['\\caption', '\\caption{${}}', 'caption'],
  ['\\item', '\\item ${}', 'list item'],
  ['\\frac', '\\frac{${a}}{${b}}', 'fraction'],
  ['\\sqrt', '\\sqrt{${}}', 'root'],
  ['\\sum', '\\sum_{${i=1}}^{${n}}', 'sum'],
  ['\\prod', '\\prod_{${i=1}}^{${n}}', 'product'],
  ['\\int', '\\int_{${a}}^{${b}}', 'integral'],
  ['\\mathbf', '\\mathbf{${}}', 'bold math'],
  ['\\mathcal', '\\mathcal{${}}', 'calligraphic'],
  ['\\mathbb', '\\mathbb{${}}', 'blackboard'],
  ['\\hat', '\\hat{${}}', 'hat'],
  ['\\bar', '\\bar{${}}', 'bar'],
  ['\\left(', '\\left( ${} \\right)', 'sized parentheses'],
  ['\\newcommand', '\\newcommand{\\${name}}{${body}}', 'macro'],
  ['\\begin{itemize}', '\\begin{itemize}\n\t\\item ${}\n\\end{itemize}', 'bullet list'],
  ['\\begin{enumerate}', '\\begin{enumerate}\n\t\\item ${}\n\\end{enumerate}', 'numbered list'],
  ['\\begin{equation}', '\\begin{equation}\n\t${}\n\\end{equation}', 'numbered equation'],
  ['\\begin{align}', '\\begin{align}\n\t${a} &= ${b} \\\\\n\t${c} &= ${d}\n\\end{align}', 'aligned equations'],
  ['\\begin{table}', '\\begin{table}[!t]\n\\caption{${Caption}}\n\\centering\n\\begin{tabular}{lc}\n\\hline\n${Method} & ${Score} \\\\\n\\hline\nA & 0.0 \\\\\n\\hline\n\\end{tabular}\n\\end{table}', 'table'],
  ['\\begin{tabular}', '\\begin{tabular}{${lc}}\n\\hline\n${a} & ${b} \\\\\n\\hline\n\\end{tabular}', 'tabular'],
  ['\\begin{quote}', '\\begin{quote}\n\t${}\n\\end{quote}', 'quotation'],
];

const GREEK = ['alpha', 'beta', 'gamma', 'delta', 'epsilon', 'theta', 'lambda', 'mu', 'pi', 'rho', 'sigma', 'tau', 'phi', 'omega',
  'Gamma', 'Delta', 'Theta', 'Lambda', 'Sigma', 'Phi', 'Omega', 'leq', 'geq', 'neq', 'approx', 'times', 'cdot', 'infty', 'partial',
  'nabla', 'rightarrow', 'leftarrow', 'Rightarrow', 'in', 'subset', 'cup', 'cap', 'forall', 'exists', 'log', 'exp', 'max', 'min',
  'arg', 'ldots', 'cdots', 'quad', 'hline', 'noindent', 'centering', 'maketitle'];

const ENVS = ['itemize', 'enumerate', 'description', 'equation', 'equation*', 'align', 'align*', 'gather', 'multline', 'table',
  'table*', 'figure', 'tabular', 'center', 'quote', 'abstract', 'IEEEkeywords', 'thebibliography', 'verbatim'];

const COMMAND_OPTIONS: Completion[] = [
  ...COMMANDS.map(([label, tpl, detail]) => snippetCompletion(tpl, { label, detail, type: label.startsWith('\\begin') ? 'type' : 'function' })),
  ...GREEK.map((g) => ({ label: `\\${g}`, type: 'keyword' })),
];

/** Completes \commands, environment names, \cite keys (from \bibitem) and \ref labels (from \label). */
export function latexCompletions(ctx: CompletionContext): CompletionResult | null {
  const before = ctx.state.sliceDoc(Math.max(0, ctx.pos - 240), ctx.pos);
  const arg = /\\(cite[tp]?|ref|autoref|cref|eqref|begin|end)\{([^{}\n]*)$/.exec(before);
  if (arg) {
    const typed = (arg[2].split(',').pop() ?? '').trimStart();
    const doc = ctx.state.doc.toString();
    let options: Completion[];
    if (arg[1].startsWith('cite')) {
      options = [...doc.matchAll(/\\bibitem(?:\[[^\]]*\])?\{([^{}]+)\}\s*([^\n]{0,90})/g)].map((m) => ({
        label: m[1], detail: m[2].replace(/\\[a-z]+\{?|[{}`']/gi, '').slice(0, 60), type: 'variable',
      }));
    } else if (arg[1] === 'begin' || arg[1] === 'end') {
      options = ENVS.map((e) => ({ label: e, type: 'type' }));
    } else {
      options = [...new Set([...doc.matchAll(/\\label\{([^{}]+)\}/g)].map((m) => m[1]))].map((l) => ({ label: l, type: 'constant' }));
    }
    return { from: ctx.pos - typed.length, options, validFor: /^[\w:.*-]*$/ };
  }
  const word = ctx.matchBefore(/\\[a-zA-Z]*/);
  if (!word || (word.from === word.to && !ctx.explicit)) return null;
  return { from: word.from, options: COMMAND_OPTIONS, validFor: /^\\[a-zA-Z({]*$/ };
}

// ---------------------------------------------------------------- toolbar actions

/** Wraps each selection in before/after; an empty selection gets the cursor between them. */
export function wrap(view: EditorView, before: string, after: string) {
  const tr = view.state.changeByRange((range) => {
    const text = view.state.sliceDoc(range.from, range.to);
    return {
      changes: { from: range.from, to: range.to, insert: before + text + after },
      range: text
        ? EditorSelection.range(range.from + before.length, range.from + before.length + text.length)
        : EditorSelection.cursor(range.from + before.length),
    };
  });
  view.dispatch(tr, { scrollIntoView: true, userEvent: 'input' });
  view.focus();
}

/** Inserts a block on its own lines at the cursor; `|` in the text marks where the cursor goes. */
export function insertBlock(view: EditorView, text: string) {
  const { from, to } = view.state.selection.main;
  const line = view.state.doc.lineAt(from);
  const selected = view.state.sliceDoc(from, to);
  let body = text.replace('%SEL%', selected);
  const lead = from === line.from ? '' : '\n';
  const tail = to === view.state.doc.lineAt(to).to ? '\n' : '\n';
  body = lead + body + tail;
  const caret = body.indexOf('|');
  const insert = body.replace('|', '');
  view.dispatch({
    changes: { from, to, insert },
    selection: EditorSelection.cursor(from + (caret >= 0 ? caret : insert.length)),
    scrollIntoView: true, userEvent: 'input',
  });
  view.focus();
}

/** Moves the cursor to a line and puts it in view. */
export function gotoLine(view: EditorView, line: number) {
  const n = Math.max(1, Math.min(view.state.doc.lines, line));
  const l = view.state.doc.line(n);
  view.dispatch({ selection: EditorSelection.range(l.from, l.to), effects: EditorView.scrollIntoView(l.from, { y: 'center' }) });
  view.focus();
}

/** Shows the server's diagnostics in the gutter and under the text. */
export function showDiagnostics(view: EditorView, diags: LatexDiagnostic[]) {
  const doc = view.state.doc;
  const items: Diagnostic[] = diags.map((d) => {
    const l = doc.line(Math.max(1, Math.min(doc.lines, d.line || 1)));
    return { from: l.from, to: Math.max(l.from, l.to), severity: d.severity === 'error' ? 'error' : 'warning', message: d.message };
  });
  view.dispatch(setDiagnostics(view.state, items));
}

/** Headings in the source, for the outline jump list: [{line, level, title}]. */
export function sourceOutline(src: string) {
  const out: { line: number; level: number; title: string }[] = [];
  src.split('\n').forEach((text, i) => {
    const m = /^\s*\\(section|subsection|subsubsection)\*?\{(.+?)\}\s*$/.exec(text);
    if (m) out.push({ line: i + 1, level: m[1] === 'section' ? 0 : m[1] === 'subsection' ? 1 : 2, title: m[2].replace(/\\[a-z]+\{|[{}]/gi, '') });
    else if (/\\begin\{(abstract|thebibliography)\}/.test(text)) out.push({ line: i + 1, level: 0, title: /abstract/.test(text) ? 'Abstract' : 'References' });
  });
  return out;
}
