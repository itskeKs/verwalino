"""Named, independent rendered-design checks for the screen journeys."""
import json
import os
from datetime import date
from pathlib import Path
import re

from playwright.async_api import expect
from pytest_bdd import given, parsers, then, when

from tests.bdd.steps.browser_common import browser_step

CAPTURES = Path(__file__).resolve().parents[4] / "docs/assets/design/foundation"

DEBT = Path(__file__).resolve().parents[4] / "frontend/src/lib/designExceptions.json"
PREVIEW = json.loads(DEBT.read_text())["preview"]

AUDIT = r"""names => {
  const preview = PREVIEW_DEBT;
  const failures = [], debt = [];
  const rect = e => e.getBoundingClientRect();
  const style = e => getComputedStyle(e);
  // A `display: contents` element (`.breakable-token`, a wrapper that hands its children to a grid) has no box of its own: what it
  // holds is drawn in the box around it. It is never measured, holds no button group and clips and scrolls nothing; its text is read
  // and measured where it is drawn, and its children stand in its place among the children of that box (`laidOut`).
  const boxless = e => style(e).display === 'contents';
  const boxOf = e => { while (boxless(e)) e = e.parentElement; return e; };
  const around = e => boxOf(e.parentElement);
  const laidOut = parent => [...parent.children].flatMap(e => boxless(e) ? laidOut(e) : [e]);
  // What an element holds is on screen (`drawn`); it also has a box of its own to measure (`visible`).
  const drawn = e => {
    const box = boxOf(e);
    return box.checkVisibility({opacityProperty:true, visibilityProperty:true}) && box.getClientRects().length
      && !e.closest('.sr-only, [hidden], script, style, option');
  };
  const visible = e => !boxless(e) && drawn(e);
  const scrolls = (e, axis) => !boxless(e) && ['auto','scroll'].includes(style(e)[axis]);
  const all = selector => [...document.querySelectorAll(selector)].filter(visible);
  const elements = [...document.querySelectorAll("body, body *")].filter(drawn);
  const text = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(" ").trim();
  const palette = /^(?:[\w-]+:)*(?:bg|text|border|outline)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d+/;
  let name;
  function fail(e, property, value) {
    if (preview.checks.includes(name) && e?.closest(preview.selector)) return;
    const selector = e ? e.localName + (e.id ? '#' + e.id : [...e.classList].map(c => '.'+c).join('')) : 'document';
    const own = e && ((name === 'stretch' && property === 'width' && [...e.classList].some(c => c.startsWith('w-'))) ||
      (name !== 'height' && name !== 'stretch' && name !== 'textsize' && e.style[property]) ||
      (name === 'stretch' && property === 'width' && e.style.width) || (name === 'colour' && [...e.classList].some(c => palette.test(c))));
    (own ? debt : failures).push(name + ' ' + selector + ' ' + property + '=' + value);
  }
  const mobile = innerWidth < 900;
  const button = '.btn,button:not([class])';
  const scope = e => e.closest('dialog,[role=dialog],.app-main,main,header.app-topbar,nav') || document.body;
  const controls = all(button + ',input:not([type=checkbox],[type=radio],[type=file],[type=hidden],[type=range],[type=color]),.ui-select-trigger,.ui-date-entry').filter(e => e.closest('dialog,[role=dialog],.app-main,main'));
  const interactive = all('button,.btn,[role=button],.today-quick-action,a[href],.link,input:not([type=checkbox],[type=radio],[type=hidden]),textarea,select,summary')
    .filter(e => !e.matches('.ui-select-carrier,.ui-date-carrier'));
  const buttons = controls.filter(e => e.matches(button));
  const groups = new Map();
  for (const e of buttons) {
    if (!groups.has(around(e))) groups.set(around(e), []);
    groups.get(around(e)).push(e);
  }
  function contents(e) {
    const range = document.createRange();
    range.selectNodeContents(e);
    return range;
  }
  const content = e => contents(e).getBoundingClientRect();
  // What to ask for an element's rectangles: itself, or what it holds when it has no box.
  const measured = e => boxless(e) ? contents(e) : e;
  // The boxes of a text node's glyphs, without the spaces around them.
  function glyphs(node) {
    const from = node.textContent.search(/\S/);
    if (from < 0) return [];
    const range = document.createRange();
    range.setStart(node, from);
    range.setEnd(node, node.textContent.trimEnd().length);
    return [...range.getClientRects()].filter(r => r.width);
  }
  // The lines of an element's visible text, top to bottom: {top, bottom, left}.
  function textLines(element) {
    const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
    const boxes = [], lines = [];
    for (let node; (node = walker.nextNode());) if (drawn(node.parentElement)) boxes.push(...glyphs(node));
    for (const box of boxes.sort((a, b) => a.top - b.top || a.left - b.left)) {
      const line = lines.at(-1);
      if (line && box.top < line.bottom - 2) {
        line.left = Math.min(line.left, box.left);
        line.bottom = Math.max(line.bottom, box.bottom);
      } else lines.push({top: box.top, bottom: box.bottom, left: box.left});
    }
    return lines;
  }
  // Measures where the flow puts things: a sticky notice or bar is not where scrolling has pinned it over the content beside it.
  function inFlow(measure) {
    const pinned = [...document.querySelectorAll('*')].filter(e => style(e).position === 'sticky').map(e => [e, e.style.position]);
    for (const [e] of pinned) e.style.position = 'static';
    try { measure(); } finally { for (const [e, before] of pinned) e.style.position = before; }
  }
  const checks = {
    ownControls() {
      for (const e of all('input[type=checkbox],input[type=radio]'))
        if (style(e).appearance !== 'none') fail(e,'native choice',style(e).appearance);
      for (const e of all('.ui-file-field, label:has(> .ui-file), .ui-file:not(.ui-file-field > *, label > *)')) {
        const prev = e.previousElementSibling;
        if (!prev || !drawn(prev)) continue;
        const above = measured(prev).getBoundingClientRect();
        const gap = rect(e).top - above.bottom;
        if (above.left < rect(e).right && above.right > rect(e).left && gap < 8)
          fail(e,'upload gap',gap);
      }
      // Chromium returns the host's computed style for this internal pseudo-element.
      const cancel = '::-webkit-search-cancel-button';
      const hidden = [...document.styleSheets].filter(sheet => !sheet.disabled &&
        (!sheet.href || new URL(sheet.href).origin === location.origin)).flatMap(sheet => [...sheet.cssRules])
        .filter(rule => rule.selectorText?.endsWith(cancel) && rule.style.display === 'none');
      for (const e of all('input[type=search]'))
        if (!hidden.some(rule => e.matches(rule.selectorText.slice(0, -cancel.length))))
          fail(e,'native search clear',e.type);
      for (const e of all('input[type=number]'))
        if (style(e).appearance !== 'textfield') fail(e,'spinner',style(e).appearance);
      for (const e of all('textarea'))
        if (style(e).resize !== 'none') fail(e,'resize',style(e).resize);
      for (const e of all('main details > summary'))
        if (style(e).listStyleType !== 'none' || getComputedStyle(e,'::after').content === 'none')
          fail(e,'marker',style(e).listStyleType);
      for (const e of all('input[list],input[type=file]:not(.ui-file-input)'))
        fail(e,'native control',e.type);
    },
    frame() {
      const bars = all('.app-topbar'), nav = all('.app-desktop-nav'), menu = all('.app-menu-button');
      for (const bar of bars) for (const control of bar.querySelectorAll('a,button')) {
        if (visible(control) && (rect(control).top < rect(bar).top || rect(control).bottom > rect(bar).bottom))
          fail(control, 'outside top bar', rect(control).bottom);
      }
      if (bars.length !== 1) fail(null, '.app-topbar', bars.length);
      if (document.querySelector('.mobile-shortcuts')) fail(null, '.mobile-shortcuts', 'present');
      if (menu.length !== Number(mobile)) fail(null, '.app-menu-button', menu.length);
      if (nav.length !== Number(!mobile)) fail(null, '.app-desktop-nav', nav.length);
      for (const e of nav) if (rect(e).width < document.documentElement.clientWidth - .5) fail(e, 'width', rect(e).width);
      // The app shell holds the one `main` of its page.
      const mains = document.querySelectorAll('main').length;
      if (document.querySelector('.app-layout') && mains !== 1) fail(null, 'main landmarks', mains);
    },
    font() {
      for (const e of all('body, button, input, textarea, select, label, th, td, dialog, [role=dialog]'))
        if (!/^["']?Source Sans 3/.test(style(e).fontFamily)) fail(e, 'fontFamily', style(e).fontFamily);
    },
    colour() {
      const old = new Set(['rgb(33, 86, 202)','rgb(36, 86, 200)','rgb(232, 238, 253)','rgb(244, 246, 251)','rgb(18, 63, 64)']);
      for (const e of elements) {
        const s = style(e);
        for (const key of ['color','backgroundColor','borderLeftColor','borderRightColor','borderTopColor','borderBottomColor','outlineColor'])
          if (old.has(s[key])) fail(e, key, s[key]);
      }
    },
    radius() {
      for (const e of elements) {
        if (e.matches('input[type=checkbox],input[type=radio]') && style(e).appearance !== 'none') continue;
        if (style(e).borderRadius !== '0px') fail(e,'borderRadius',style(e).borderRadius);
      }
    },
    loaded() {
      const main = document.querySelector('.app-main, main');
      if (!main || /nicht gefunden|konnte nicht geladen/i.test(main.innerText) ||
          !all('button,input,textarea,select,summary,.btn').some(e => main.contains(e)))
        fail(main, 'page', 'missing record or controls');
    },
    height() {
      // A long value of a select is read in full, and its field grows by each further line.
      const wrapped = e => {
        const value = e.querySelector(':scope > .ui-select-value');
        return value && rect(e).height - 44 <= (textLines(value).length - 1) * parseFloat(style(value).lineHeight);
      };
      for (const e of controls) {
        const h = rect(e).height;
        if (h < 43.5 || (h > 44.5 && !wrapped(e) && (!e.matches(button) || content(e).height <= parseFloat(style(e).lineHeight)+1)))
          fail(e,'height',h);
      }
    },
    stretch() {
      for (const e of buttons) {
        const s = style(e), r = rect(e), c = content(e);
        const sum = (...keys) => keys.reduce((v,k) => v + (parseFloat(s[k]) || 0), 0);
        const height = c.height + sum('paddingTop','paddingBottom','borderTopWidth','borderBottomWidth');
        const width = c.width + sum('paddingLeft','paddingRight','borderLeftWidth','borderRightWidth');
        if (r.height > Math.max(44,height)+.5) fail(e,'height',r.height);
        if (mobile && around(e).matches('.actions,.form-actions,.property-actions,.header-row')) continue;
        // A stacked row's unlabelled cell holds its actions, and each fills the row on purpose (ui/table.css): a table is stacked
        // below 900 px, a `wide` one below 1024 px and a `wide="xl"` one below 1280 px.
        const cell = e.closest('.table-wrap td:not([data-header], [data-label]:not([data-label=""]))');
        if (cell && style(cell).display === 'block') continue;
        // A button with a record's own text (`.btn--data`) that wraps stands as wide as the row it is limited by: the lines of its
        // label end short of the box by less than one character.
        const holder = around(e), box = style(holder);
        if (e.matches('.btn--data') && r.width >= holder.clientWidth - parseFloat(box.paddingLeft) - parseFloat(box.paddingRight) - 1) continue;
        if (r.width > Math.max(width,sum('minWidth'))+1) fail(e,'width',r.width);
      }
      // The actions of a header row, a group or its one button, fill the row below 900 px, as the cards do (index.css `.header-row`).
      if (mobile) for (const row of all('.header-row')) {
        const inner = rect(row).width - parseFloat(style(row).paddingLeft) - parseFloat(style(row).paddingRight);
        for (const e of laidOut(row).filter(e => visible(e) && e.matches('.actions, .btn, button:not([class])')))
          if (rect(e).width < inner - 1) fail(e,'width',rect(e).width);
      }
    },
    cardbuttons() {
      // Below 900 px the buttons of one card either all fill their row (an `.actions` group) or none does: never both.
      // A button is a `.btn`, a `button` of any other class, or an element with `role=button`; the parts of a field (the trigger of a
      // select, the buttons of a calendar) and the close button of a notice are not.
      if (!mobile) return;
      const part = '.ui-select-trigger, .ui-select-option, .ui-date-nav, .ui-date-day, .ui-date-icon, .notice-close, [role=option], [role=combobox], [role=tab]';
      const like = all('.btn, button, [role=button]').filter(e => !e.matches(part) && e.closest('.app-main, main'));
      // The row a button can fill is the content box of the box that holds it, which may be a padded child of the card: borders and
      // padding are not part of it.
      const rowOf = e => {
        let box = e.parentElement;
        while (box.parentElement && /^(contents|inline)$/.test(style(box).display)) box = box.parentElement;
        return rect(box).width - ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth']
          .reduce((sum, key) => sum + (parseFloat(style(box)[key]) || 0), 0);
      };
      for (const card of all('.card')) {
        const own = like.filter(e => e.closest('.card') === card && !e.closest('table, dialog, [role=dialog]'));
        const filling = own.filter(e => rect(e).width >= rowOf(e) - 1);
        if (filling.length && filling.length < own.length)
          for (const e of own) if (!filling.includes(e)) fail(e, 'card buttons', [rect(e).width, rowOf(e)]);
      }
    },
    amounts() {
      // An amount stays on one line, and a table cell that holds nothing but amounts sits at the right of its column
      // (`.numeric`), with its heading. A table without a heading row is a list of facts: its values stand at the start.
      // An amount with a direction reads as the word and the unsigned amount („Guthaben 144,60 €“), never with a minus (#1401):
      // in a cell, a list item or a paragraph, beside the words of a balance and the words of a payment („Zahlung vom …“, „Rückzahlung vom …“).
      // The old form, the word in brackets after the amount („-600,00 € (Guthaben)“), says the direction in a second place and fails
      // wherever it stands.
      const token = /-?\d{1,3}(?:\.\d{3})*,\d{2}\s*€/gu;
      const owedWords = /Guthaben|Nachzahlung|Rückstand|(?<!\p{L})(?:Zahlung|Rückzahlung)(?!\p{L})/u, directionWords = /Guthaben|Nachzahlung|Rückstand|Offen|Zahlung/gu;
      for (const e of all('td, th, dd, .amount, output'))
        if (/\d,\d{2}\s*€\s*\((?:Guthaben|Rückstand|Nachzahlung|Offen)\)/.test(e.textContent)) fail(e, 'direction word in brackets', e.textContent.trim().slice(0, 40));
      for (const cell of all('td, th, dd, li, p')) {
        // A paragraph or an item inside a cell is part of that cell's text, which is checked as a whole.
        if (cell.matches('li, p') && cell.parentElement.closest('td, th, dd')) continue;
        // The one-line rule is the table's; a sentence wraps where it needs to.
        const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
        const range = document.createRange();
        for (let node; cell.matches('td, th, dd') && (node = walker.nextNode());) for (const match of node.data.matchAll(token)) {
          range.setStart(node, match.index);
          range.setEnd(node, match.index + match[0].length);
          const lines = [...range.getClientRects()].filter(r => r.width);
          if (lines.some(r => r.top > lines[0].top + 1)) fail(cell, 'amount split', match[0]);
        }
        const row = cell.closest('tr, dl > div') ?? cell;
        if (/[-−]\d{1,3}(?:\.\d{3})*,\d{2}\s*€/u.test(cell.textContent) && owedWords.test(row.textContent))
          fail(cell, 'signed amount with a direction word', row.textContent.trim().slice(0, 60));
        const table = cell.closest('table');
        if (!cell.matches('td') || style(cell).display !== 'table-cell' || !table?.tHead) continue;
        // A cell without an amount (a status „Offen“) is no number column.
        const unsigned = cell.textContent.replace(token, ''), rest = unsigned.replace(directionWords, '');
        if (unsigned === cell.textContent || rest.replace(/[\s()\d]/gu, '')) continue;
        const align = style(cell).textAlign;
        if (!/^(right|end)$/.test(align)) fail(cell, 'amount alignment', align);
        const head = table.tHead.rows[table.tHead.rows.length - 1];
        if (head.cells.length === cell.parentElement.cells.length && style(head.cells[cell.cellIndex]).textAlign !== align)
          fail(head.cells[cell.cellIndex], 'amount heading alignment', style(head.cells[cell.cellIndex]).textAlign);
      }
    },
    dates() {
      // A date in a table cell or beside its term stays on one line, and an IBAN wraps only between its groups, however long the free
      // text beside them is. The `words` check skips a token of digits, so it does not see „01.01.20 / 24“.
      for (const cell of all('td, th, dd')) {
        const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
        const range = document.createRange();
        for (let node; (node = walker.nextNode());) {
          const pieces = [...node.data.matchAll(/(?<!\d)\d{2}\.\d{2}\.\d{4}(?!\d)/g)].map(match => ['date split', match.index, match[0]]);
          for (const iban of node.data.matchAll(/\b[A-Z]{2}\d{2}(?: [A-Z\d]{1,4}){3,}/g))
            for (const group of iban[0].matchAll(/\S+/g)) pieces.push(['IBAN group split', iban.index + group.index, group[0]]);
          for (const [property, index, value] of pieces) {
            range.setStart(node, index);
            range.setEnd(node, index + value.length);
            const lines = [...range.getClientRects()].filter(r => r.width);
            if (lines.some(r => r.top > lines[0].top + 1)) fail(cell, property, value);
          }
        }
      }
    },
    pagebox() {
      // The app shell is as tall as the window and its page scrolls inside `.app-main`, downwards only: neither the document nor the page
      // is larger than its content. A hidden box that is positioned against the body (the heading row of a stacked table) makes the
      // document taller, and the reader scrolls past the end of the page into an empty screen. A text without a place to break runs out
      // of its box and makes the page wider; the box itself stays in its place, so `overflow` does not see it.
      if (!document.querySelector('.app-layout')) return;
      const root = document.scrollingElement;
      if (root.scrollHeight > root.clientHeight + 1) {
        const outside = [...document.querySelectorAll('.app-layout *')].filter(e => style(e).position === 'absolute' && e.offsetParent === document.body
          && rect(e).bottom + scrollY > root.clientHeight + 1);
        for (const e of outside.length ? outside : [root]) fail(e, 'document height', [root.scrollHeight, root.clientHeight]);
      }
      for (const main of all('.app-main')) if (main.scrollWidth > main.clientWidth + 1) fail(main, 'page width', [main.scrollWidth, main.clientWidth]);
    },
    amountfields() {
      // An amount field is one column of the form grid. In a table cell it fills the cell, in a dialog its one column, in an item row it keeps 12 rem.
      for (const e of all('input[inputmode=decimal]')) {
        if (e.closest('td, th, dialog, [role=dialog], .actions, .weg-item-amount')) continue;
        if (!e.closest('.form-grid')) fail(e, 'amount field outside the form grid', e.getAttribute('aria-label') ?? e.closest('label')?.innerText.slice(0, 40));
      }
    },
    fits() {
      for (const e of buttons) if (e.scrollWidth > e.clientWidth+1 || e.scrollHeight > e.clientHeight+1)
        fail(e,'content',[e.scrollWidth,e.clientWidth,e.scrollHeight,e.clientHeight]);
    },
    equal() {
      for (const group of groups.values()) group.forEach((e,i) => {
        for (const sibling of group.slice(0,i)) {
          const a = rect(e), b = rect(sibling);
          if (Math.abs(a.top-b.top)<=1 && Math.abs(a.height-b.height)>.5) fail(e,'heights',[a.height,b.height]);
        }
      });
    },
    groups() {
      for (const [parent, children] of groups) if (children.length >= 2 &&
          !parent.matches('.actions,.form-actions,.property-actions,.dialog-footer,.bank-review-actions,.select-caption-row,.select-caption-column'))
        fail(parent,'buttons',children.length);
    },
    dialog() {
      const dialogs = all('dialog, [role=dialog]:not(.navigation-drawer)');
      if (!dialogs.length) fail(null,'dialog','missing');
      for (const e of dialogs) {
        const r = rect(e), s = style(e);
        if (s.borderTop !== '3px solid rgb(35, 69, 53)') fail(e,'borderTop',s.borderTop);
        if (s.borderRadius !== '0px') fail(e,'borderRadius',s.borderRadius);
        if (mobile ? r.top !== 8 || r.left !== 8 || innerWidth-r.right !== 8 : r.top < 0 || r.top > 96)
          fail(e,'insets',[r.top,r.left,innerWidth-r.right]);
        const close = e.querySelector('.dialog-close');
        if (!close || rect(close).width !== 44 || rect(close).height !== 44)
          fail(e,'close',close ? [rect(close).width,rect(close).height] : 'missing');
      }
    },
    apierror() {
      for (const e of elements) if (/^ApiError:/.test(text(e))) fail(e,'text',text(e));
    },
    native() {
      for (const e of all('input[type=checkbox], input[type=radio]'))
        if (style(e).appearance !== 'none') fail(e,'appearance',style(e).appearance);
      for (const e of all('input[type=number]'))
        if (style(e).appearance !== 'textfield' && getComputedStyle(e,'::-webkit-inner-spin-button').appearance !== 'none')
          fail(e,'spinner','visible');
      for (const e of all('textarea')) if (style(e).resize !== 'none') fail(e,'resize',style(e).resize);
      for (const e of all('summary')) if (style(e).display.includes('list-item') && style(e).listStyleType !== 'none')
        fail(e,'listStyleType',style(e).listStyleType);
    },
    overflow() {
      for (const card of all('.card.grid')) for (const block of laidOut(card).filter(visible)) {
        if (rect(block).right > rect(card).right + .5 || rect(block).left < rect(card).left - .5)
          fail(block, 'card bounds', [rect(block).width, rect(card).width]);
      }
      for (const main of all('.app-main')) {
        const right = rect(main).left + main.clientWidth - parseFloat(style(main).paddingRight);
        const left = rect(main).left + parseFloat(style(main).paddingLeft);
        for (const e of all('.app-main *')) {
          const box = rect(e);
          const modal = e.closest('dialog:modal, :popover-open');
          if (modal ? box.left >= -.5 && box.right <= innerWidth+.5 : box.right <= right+.5 && box.left >= left-.5) continue;
          if (e.closest('table')) debt.push('table overflow ' + e.localName);
          else fail(e,'bounds',[box.left,box.right,left,right]);
        }
      }
    },
    tablefit() {
      // The popover of an open calendar is bounded on purpose (`max-height`) and scrolls itself: the walk up from its day grid
      // ends there, so the grid still has to fit its popover.
      for (const e of all('table')) {
        if (rect(e).width > around(e).clientWidth + .5) fail(e,'width',[rect(e).width, around(e).clientWidth]);
        for (let p=e.parentElement; p && !p.matches('.app-main, body, .ui-date-calendar'); p=p.parentElement)
          if (scrolls(p, 'overflowX')) fail(p,'overflowX',style(p).overflowX);
      }
    },
    reach() {
      // The action of a table row is where its button is drawn: the centre of the button hits the button (or something inside
      // it). A panel, a card or a neighbouring cell lying over it would take the click.
      // Bringing an action to the centre scrolls the page and the app's own scroller; both go back where they were, or a check
      // after this one measures a form that sits above the viewport and scroll anchoring moves it when the check edits the DOM.
      const offsets = e => e.scrollTop || e.scrollLeft;
      const scrolled = new Map([...document.querySelectorAll('*')].filter(offsets).map(e => [e, [e.scrollLeft, e.scrollTop]]));
      const page = [scrollX, scrollY];
      // A modal dialog covers the page on purpose: only the actions of a table inside the dialog are checked then.
      const modals = all('dialog:modal, [role=dialog]');
      for (const action of all('table tbody tr :is(button, a.btn, [role=button])').filter(e => !modals.length || modals.some(m => m.contains(e)))) {
        action.scrollIntoView({block: 'center', inline: 'center'});
        const box = rect(action), hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
        if (!hit) fail(action, 'action off screen', [box.left, box.top]);
        else if (hit !== action && !action.contains(hit))
          fail(action, 'action covered', hit.localName + [...hit.classList].map(c => '.' + c).join(''));
      }
      for (const e of document.querySelectorAll('*')) if (offsets(e) && !scrolled.has(e)) e.scrollTo({left: 0, top: 0, behavior: 'instant'});
      for (const [e, [left, top]] of scrolled) e.scrollTo({left, top, behavior: 'instant'});
      scrollTo({left: page[0], top: page[1], behavior: 'instant'});
    },
    headings() {
      // A line under the title of a heading (a property and unit, a contract date: smaller type in the heading) is a line of its
      // own at a step of the scale from the title. Inline, it runs into the title's last word.
      const scale = [6, 8, 16, 24];
      for (const heading of all('h1,h2,h3,h4,h5,h6')) {
        const parts = laidOut(heading).filter(part => visible(part) && text(part) && !part.matches('.badge,.btn,a,svg') &&
          parseFloat(style(part).fontSize) < parseFloat(style(heading).fontSize));
        for (const part of parts) {
          if (/^inline/.test(style(part).display)) { fail(part, 'inline sub-line', part.innerText.slice(0, 30)); continue; }
          const title = document.createRange();
          title.selectNodeContents(heading);
          title.setEndBefore(part);
          // The title's line box, not its glyphs: the half-leading of the line height belongs to the title (rounded to a pixel).
          // A title that wraps (a long name) has its line box under its last line.
          const lines = title.getClientRects(), glyphs = lines[lines.length - 1] || title.getBoundingClientRect();
          const line = parseFloat(style(heading).lineHeight) || parseFloat(style(heading).fontSize) * 1.2;
          const gap = rect(part).top - (glyphs.bottom + (line - glyphs.height) / 2);
          if (!scale.some(step => Math.abs(step - gap) < 1)) fail(part, 'gap to the title', gap);
        }
      }
    },
    keyvalue() {
      // A key/value table has no header row and starts with a row header; then every row of it is one row header and one value, and it
      // looks the same wherever it sits: the same inset and fill of its labels, rows of at least 44 px (side by side), values that
      // align alike, to the start (right alignment is for the numbers of a table column, not for one value of a list of different
      // things), and on a page with several of them the label columns start and end alike, measured from the table's own edge.
      // Not covered: a table whose first row is no row header (it cannot be told from a table that lost its header row), and the
      // label column of a stacked table (below 900 px a label is a block over its value).
      const tables = all('table').filter(t => !t.tHead && t.tBodies.length && t.tBodies[0].rows[0]?.cells[0]?.matches('th[scope=row]'));
      const looks = new Map(), columns = new Map();
      for (const t of tables) {
        for (const row of [...t.tBodies].flatMap(b => [...b.rows]).filter(visible)) {
          if (row.cells.length !== 2 || !row.cells[0].matches('th[scope=row]')) {
            fail(row, 'key/value row', [...row.cells].map(c => c.localName + (c.getAttribute('scope') ? '[scope=' + c.getAttribute('scope') + ']' : '')).join(' '));
            continue;
          }
          const th = row.cells[0], own = style(th), value = row.cells[1];
          if (!['left','start'].includes(style(value).textAlign)) fail(value,'value alignment',style(value).textAlign);
          if (!mobile && rect(row).height < 43.5) fail(row,'row height',rect(row).height);
          // Side by side (not stacked): the values get at least 120 px, and beside more than 300 px of them a label keeps one line.
          // An unbroken string somebody typed (the name of a statement line) may wrap once the column has its full width (28rem).
          if (rect(value).left >= rect(th).right - 1) {
            if (rect(value).width < 119.5) fail(value,'value column width',rect(value).width);
            if (rect(value).width > 300 && !(rect(th).width > 400 && th.querySelector('.breakable-token')) && textLines(th).length > 1) fail(th,'label lines ' + th.innerText.slice(0,40),textLines(th).length);
          }
          looks.set(own.paddingLeft + ' ' + own.backgroundColor, th);
          columns.set(Math.round(rect(th).left - rect(t).left) + ' ' + Math.round(rect(th).width), th);
        }
      }
      if (looks.size > 1) fail([...looks.values()][1], 'label look', [...looks.keys()].join(' | '));
      if (!mobile && columns.size > 1) fail([...columns.values()][1], 'label column (start, width)', [...columns.keys()].join(' | '));
    },
    lastrule() {
      // The rows of a list have a rule between neighbours, none after the last row: it would float above the edge of the card.
      // A row with a rule above and below counts too; only a row that is boxed on every side (a tile) is not a ruled row.
      for (const list of all('ul, ol')) {
        const last = laidOut(list).filter(visible).at(-1);
        if (!last) continue;
        const s = style(last);
        if (parseFloat(s.borderBottomWidth) > 0 && s.borderBottomStyle !== 'none' && !parseFloat(s.borderLeftWidth))
          fail(last, 'rule after the last row', s.borderBottomWidth);
      }
    },
    cardinset() {
      // The cards of one page that hold a section (they start with a heading, or with a header row that holds it) have one inset,
      // whatever they hold. A tile of figures (the counts of a batch) has no heading and is smaller on purpose.
      const insets = new Map();
      const titled = card => laidOut(card).some(e => e.matches('h2, h3') || (e.matches('.header-row') && laidOut(e).some(t => t.matches('h2, h3'))));
      for (const card of all('.card').filter(titled))
        insets.set(style(card).paddingLeft + ' ' + style(card).paddingTop, card);
      if (insets.size > 1) fail([...insets.values()][1], 'card inset', [...insets.keys()].join(' | '));
    },
    linkline() {
      // A link in a sentence keeps its 44 px target with a hit area (`::after`, as in ui/table.css), not with a box taller than its
      // lines: that box would push the line, and the visible text with it, further from its neighbours than their gap.
      // A paragraph that holds nothing but links, with what separates them („A, B“, „A · B“), is no sentence: the back link and a row
      // of links are targets of their own. It is one when a word or a number stands before the first link or after the last one.
      const sentence = paragraph => {
        const links = [...paragraph.querySelectorAll('a[href]:not(.btn)')];
        const walker = document.createTreeWalker(paragraph, NodeFilter.SHOW_TEXT);
        for (let node; (node = walker.nextNode());) {
          if (!/[\p{L}\p{N}]/u.test(node.textContent) || !drawn(node.parentElement) || links.some(link => link.contains(node))) continue;
          if (links[0].compareDocumentPosition(node) & Node.DOCUMENT_POSITION_PRECEDING
              || links.at(-1).compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING) return true;
        }
        return false;
      };
      for (const link of all('p a[href]:not(.btn)').filter(a => sentence(a.closest('p')))) {
        const s = style(link.closest('p')), line = parseFloat(s.lineHeight) || parseFloat(s.fontSize) * 1.5;
        const range = document.createRange();
        range.selectNodeContents(link);
        const lines = new Set([...range.getClientRects()].map(box => Math.round(box.top / 4))).size || 1;
        const tall = [...link.getClientRects()].find(box => box.height > lines * line + 1);
        if (tall) fail(link, 'box taller than its lines ' + link.innerText.slice(0, 24), tall.height);
      }
    },
    captions() {
      // The caption of a table spans the table, stacked or not: a caption that shrinks to its widest word is one letter per line.
      for (const caption of all('caption')) {
        const table = caption.closest('table');
        if (table && rect(caption).width < rect(table).width - 1)
          fail(caption, 'table caption ' + caption.innerText.slice(0,40), [rect(caption).width, rect(table).width]);
      }
      // Every choice label, in a form or outside it: the box keeps 8 px to its text, the text is centred on the box, every line of it
      // starts at one x, and the label is a 44 px target. The two design previews of the settings page draw their own.
      for (const label of all('label:has(> input:is([type=checkbox],[type=radio])):not(.theme-option)')) {
        const field = label.querySelector(':scope > input:is([type=checkbox],[type=radio])');
        if (!visible(field)) continue;
        const who = label.innerText.slice(0,40), box = rect(field), lines = textLines(label);
        if (rect(label).height < 43.5) fail(field, 'choice height ' + who, rect(label).height);
        if (!lines.length) continue;
        const range = document.createRange();
        range.selectNodeContents(label);
        range.setStartAfter(field);
        const caption = range.getBoundingClientRect();
        const gap = lines[0].left - box.right;
        const offset = (caption.top + caption.bottom - box.top - box.bottom) / 2;
        if (Math.abs(gap - 8) > .5 || Math.abs(offset) > 1) fail(field, 'choice caption ' + who, [gap, offset]);
        if (lines.some(line => Math.abs(line.left - lines[0].left) > 1))
          fail(field, 'choice caption lines ' + who, lines.map(line => line.left.toFixed(1)));
      }
      // A search and choice group has one visible caption: the search and the choice name themselves (`aria-label`).
      for (const group of all('.search-choice, .property-selector')) {
        const captions = [...group.querySelectorAll('legend, label')].filter(e => visible(e) && e.innerText.trim()
          && !(e.matches('label') && e.closest('legend')) && !e.matches(':has(> input:is([type=checkbox],[type=radio]))'));
        if (captions.length !== 1) fail(group, 'captions of a choice group', captions.map(e => e.innerText.trim()).join(' | ') || 'none');
      }
      // A stacked cell without content shows no caption over nothing (a booked month of the Hausgeld booking).
      for (const cell of all('td')) {
        const caption = getComputedStyle(cell, '::before').content;
        if (!['none', 'normal', '""'].includes(caption) && !cell.textContent.trim() && !cell.querySelector('input,select,textarea,button,a,img,svg,.badge'))
          fail(cell, 'empty cell caption', caption);
      }
      // A stacked cell that holds only a choice shows no caption of its own: the choice names itself (aria-label).
      for (const cell of all('td:has(> .choice-cell)')) {
        const caption = getComputedStyle(cell, '::before').content;
        if (!['none', 'normal', '""'].includes(caption)) fail(cell, 'choice cell caption', caption);
      }
      for (const field of all('input:not([type=hidden],[type=checkbox],[type=radio],[type=file]), textarea,.ui-select-trigger')) {
        const wrapper = field.closest('.ui-select,.ui-date') || field;
        const label = field.labels?.[0] || wrapper.closest('label');
        if (!label || !visible(label) || field.closest('[role=dialog],dialog') !== label.closest('[role=dialog],dialog')) continue;
        const box = rect(field);
        const s = style(label);
        let bottom;
        if (!label.contains(wrapper)) {
          if (rect(label).right <= box.left && rect(label).bottom > box.top) continue;
          bottom = rect(label).bottom - parseFloat(s.paddingBottom) - parseFloat(s.borderBottomWidth);
        } else {
          // A grid's anonymous text item has a line box, unlike the glyphs in a Range. The item goes on through the text of a boxless
          // element (`BreakableText`), so that whole run is wrapped.
          if (s.display === 'flex' && s.flexDirection === 'row' && rect(wrapper).left > rect(label).left) continue;
          const nodes = [...label.childNodes];
          const running = n => n.nodeType === 3 || (n.nodeType === 1 && boxless(n) && !n.contains(wrapper));
          const from = nodes.findIndex(n => running(n) && n.textContent.trim());
          if (from >= 0) {
            let to = from + 1;
            while (to < nodes.length && running(nodes[to])) to++;
            const run = nodes.slice(from, to), span = document.createElement('span');
            run[0].before(span);
            span.append(...run);
            bottom = rect(span).bottom;
            span.replaceWith(...run);
          } else {
            const child = [...label.children].find(n => !n.contains(wrapper) && n.innerText && visible(n));
            if (!child) continue;
            bottom = rect(child).bottom;
          }
        }
        const gap = box.top - bottom;
        if (Math.abs(gap - 6) > .5) fail(field,'caption '+label.innerText.slice(0,40),gap);
      }
    },
    words() {
      // A word of up to 30 characters never breaks inside the word, wherever it stands: a column that is too narrow
      // for it must grow instead (`BreakableText` gives only a longer string its break opportunities). The exception
      // is a word that is wider than the whole card it stands in (a 30-character word at 360 px): nothing could hold it.
      // A heading, a button label or a badge never breaks inside any word.
      const canvas = document.createElement('canvas').getContext('2d');
      const controls = 'button,.btn,.badge,th,[role=tab],nav a,summary,.app-nav-link';
      const seen = new Set();
      for (const e of all(controls + ',td,dt,dd,li,p')) {
        const walker = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
        const range = document.createRange();
        for (let node; (node = walker.nextNode());) {
          if (seen.has(node)) continue;
          seen.add(node);
          const parent = node.parentElement;
          // An identifier that is meant to break anywhere (a hash with `break-all`, a long token of `BreakableText`) is no word.
          if (parent.closest('.break-all,.breakable-token,code,pre')) continue;
          const control = parent.closest(controls);
          const card = parent.closest('.card,.app-main,[role=dialog]') || document.body;
          const room = card.clientWidth - parseFloat(style(card).paddingLeft) - parseFloat(style(card).paddingRight);
          const f = style(parent);
          canvas.font = `${f.fontStyle} ${f.fontWeight} ${f.fontSize} ${f.fontFamily}`;
          for (const token of node.data.matchAll(/[\p{L}\p{M}\p{N}]+/gu)) {
            range.setStart(node, token.index);
            range.setEnd(node, token.index + token[0].length);
            const lines = [...range.getClientRects()].filter(r => r.width);
            if (!lines.some(r => r.top > lines[0].top + 1)) continue;
            // An amount keeps its own rules (a number may wrap between its digits in a narrow column).
            if (!control && /^\p{N}+$/u.test(token[0])) continue;
            // A button that carries a record's own text (`.btn--data`), or the value of a select, breaks a token only when that token, in
            // one piece, is wider than the line it can offer: the pieces on the lines add up to its width. The line of a select's value is
            // the value's own width, beside the arrow.
            const data = parent.closest('.btn--data,.ui-select-value');
            if (data) {
              const holder = around(data), box = style(holder), own = style(data);
              const line = data.matches('.ui-select-value') ? data.clientWidth
                : holder.clientWidth - ['paddingLeft', 'paddingRight'].reduce((sum, key) => sum + parseFloat(box[key]), 0)
                  - ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth'].reduce((sum, key) => sum + parseFloat(own[key]), 0);
              if (lines.reduce((sum, r) => sum + r.width, 0) > line + .5) continue;
            }
            if (control || ([...token[0]].length <= 30 && canvas.measureText(token[0]).width <= room + .5)) fail(e,'split',token[0]);
          }
        }
      }
    },
    bounds() {
      if (!mobile) return;
      for (const cell of all('td[data-label], td[data-header]')) {
        if (style(cell).display === 'block' && cell.scrollHeight > cell.clientHeight + 1)
          fail(cell,'stacked cell height', [cell.scrollHeight,cell.clientHeight]);
      }
      for (const e of interactive) {
        const main = scope(e);
        const box = rect(e);
        const width = main.clientWidth - parseFloat(style(main).paddingInlineStart) - parseFloat(style(main).paddingInlineEnd);
        if (box.width > width + .5) fail(e,'control width',box.width);
        if (!e.matches('button,.btn,summary,.today-quick-action,.app-topbar a')) continue;
        // Measure the box of a select's value and the icon for screen-reader-labelled actions.
        const painted = e.querySelector(':scope > .ui-select-value, :scope > svg:has(+ .sr-only)');
        const label = painted ? rect(painted) : content(e);
        if (!label.width) continue;
        let left = 0, right = innerWidth;
        for (let p = e.parentElement; p; p = p.parentElement) {
          if (boxless(p) || style(p).overflowX === 'visible') continue;
          left = Math.max(left, rect(p).left + p.clientLeft);
          right = Math.min(right, rect(p).left + p.clientLeft + p.clientWidth);
        }
        if (label.left < left-.5 || label.right > right+.5)
          fail(e,'label '+e.innerText.slice(0,32),[label.left,label.right,left,right]);
      }
    },
    rhythm() {
      // Measure the rendered distance between neighbours (boxes, so margins count) in every layout container of
      // the page: root, sections, cards, forms, header rows, dialogs. It must lie on the scale, agree within its
      // axis, and a container that owns a gap (grid or flex) must not get a child margin on top of it.
      // Exceptions, all named: table internals (their rows draw the separators; a `colgroup` only sizes columns); control internals (icon and label
      // of a button or link, select and date composites, the top bar and navigation: the frame); bullet lists in
      // block flow (text lines); free space that `justify-content: space-*` or `align-content: space-*` hands out;
      // the one gap an auto margin sits on (the other gaps of its row stay measured); inline-level children (text
      // flow); out-of-flow children (absolute, fixed); items that span several rows of a grid; the alignment
      // slack of an item that is narrower than its grid track (max-width, justify-self: its track distance counts
      // instead of its box); and the rendered legend of a fieldset (it sits outside the fieldset's grid; its
      // margin is the caption-to-field gap that the captions check owns). A `display: contents` wrapper passes its
      // children to the nearest box. A sticky child is measured where the flow puts it, a `visibility: hidden`
      // placeholder takes its place like any other box.
      // Not measured: margin before the first or after the last child of a wrapper, padding used as spacing, the
      // inside of links and buttons, and the margin of a single child.
      const scale = [6, 8, 16, 24];
      const on = gap => scale.some(step => Math.abs(step - gap) < .5);
      const sides = {top:['margin-top'], bottom:['margin-bottom'], left:['margin-left','margin-inline-start','margin-inline'], right:['margin-right','margin-inline-end','margin-inline']};
      const flatten = rules => [...rules].flatMap(rule => rule.cssRules
        ? (rule.media && !matchMedia(rule.media.mediaText).matches ? [] : flatten(rule.cssRules)) : [rule]);
      const rules = [...document.styleSheets].flatMap(sheet => { try { return flatten(sheet.cssRules); } catch { return []; } })
        .filter(rule => rule.selectorText && rule.style);
      // Chromium reports the used length of `margin: auto`, so ask the declarations whether a side is auto.
      const auto = (e, side) => sides[side].some(prop => e.style.getPropertyValue(prop) === 'auto' ||
        rules.some(rule => rule.style.getPropertyValue(prop) === 'auto' && (() => { try { return e.matches(rule.selectorText); } catch { return false; } })()));
      const own = 'table,colgroup,thead,tbody,tfoot,tr,td,th,button,a,summary,select,textarea,input,.btn,.badge,.sr-only';
      // `.theme-option`: the two design previews of the settings page keep their own drawing until step R retires them.
      const frame = 'header.app-topbar,nav,svg,.ui-select,.ui-date,.theme-option';
      // A box takes its place whatever its paint: `visibility: hidden` and `opacity: 0` placeholders count.
      const occupies = e => e.checkVisibility() && !e.closest('.sr-only, [hidden], script, style, option');
      // The resolved tracks of a grid container as [start, end] pairs in viewport pixels, or null.
      const tracks = parent => {
        const s = style(parent);
        if (!/grid/.test(s.display)) return null;
        const axis = (list, gap, start) => {
          const sizes = list.split(/\s+/).map(parseFloat);
          if (!sizes.length || sizes.some(Number.isNaN)) return null;
          return sizes.map(size => { const track = [start, start + size]; start += size + gap; return track; });
        };
        const box = rect(parent);
        const columns = axis(s.gridTemplateColumns, parseFloat(s.columnGap) || 0, box.left + parseFloat(s.borderLeftWidth) + parseFloat(s.paddingLeft));
        const rows = axis(s.gridTemplateRows, parseFloat(s.rowGap) || 0, box.top + parseFloat(s.borderTopWidth) + parseFloat(s.paddingTop));
        return columns && rows ? {columns, rows} : null;
      };
      const overlapping = (list, low, high) => list.filter(([a, b]) => Math.min(b, high) - Math.max(a, low) > 1).length;
      // An item that is placed over several row tracks (`grid-row: 1 / span 2`) is a neighbour of none of them, however
      // short its own box is (`align-self: start`).
      const spansRows = e => {
        const s = style(e), start = parseInt(s.gridRowStart), end = parseInt(s.gridRowEnd);
        const span = /span\s+(\d+)/.exec(s.gridRowEnd + ' ' + s.gridRowStart);
        return (span && Number(span[1]) > 1) || (Number.isInteger(start) && Number.isInteger(end) && end - start > 1);
      };
      const trackAt = (list, point) => list.findIndex(([a, b]) => point >= a - .5 && point <= b + .5);
      // The app shell is the frame's. A fragment without main or dialog is measured whole.
      const roots = document.querySelector('main, dialog, [role=dialog]') ? 'main, dialog, [role=dialog]' : 'body';
      inFlow(() => { for (const parent of all(roots.split(', ').flatMap(root => [root, root + ' *']).join(', '))) {
        if (parent.matches(own) || parent.closest(frame)) continue;
        const s = style(parent), flex = /flex/.test(s.display), grid = /grid/.test(s.display);
        if (/^(inline|contents|none)$/.test(s.display) || (!flex && !grid && parent.matches('ul') && s.listStyleType !== 'none')) continue;
        const owner = (flex || grid) && (parseFloat(s.rowGap) > 0 || parseFloat(s.columnGap) > 0);
        const freeColumn = /^space-/.test(s.justifyContent) && !(flex && s.flexDirection.startsWith('column'));
        const freeRow = /^space-/.test(flex && s.flexDirection.startsWith('column') ? s.justifyContent : s.alignContent);
        const grids = tracks(parent);
        const boxes = laidOut(parent).filter(e => occupies(e) && rect(e).height && rect(e).width &&
          !e.matches('.ui-select-carrier,.ui-date-carrier,.sr-only,legend') &&
          !['absolute','fixed'].includes(style(e).position) && !/^(inline|contents)/.test(style(e).display))
          .map(e => { const box = rect(e); return {e, top:box.top, bottom:box.bottom, left:box.left, right:box.right,
            caption:e.matches('label,legend') && !e.querySelector('input,textarea,.ui-select,.ui-date')}; })
          .filter(box => !grids || (overlapping(grids.rows, box.top, box.bottom) < 2 && !spansRows(box.e)))
          .sort((a,b) => a.top-b.top || a.left-b.left);
        const rows = [];
        for (const box of boxes) {
          const last = rows.at(-1);
          if (!last || box.top >= last.bottom - .5) rows.push({top:box.top, bottom:box.bottom, cells:[box]});
          else {
            last.cells.push(box);
            last.bottom = Math.max(last.bottom,box.bottom);
          }
        }
        const seen = new Set();
        function report(e, property, value) {
          if (seen.has(property)) return;
          seen.add(property);
          fail(e, property, value);
        }
        const gaps = new Map();
        const name = e => e.localName + [...e.classList].slice(0,2).map(c => '.'+c).join('') + ' "' + (e.innerText || '').trim().slice(0,20).replace(/\s+/g,' ') + '"';
        function measure(axis, gap, before, after) {
          if (!on(gap) || (gaps.has(axis) && Math.abs(gaps.get(axis)-gap) >= .5))
            report(parent, axis+' gap', gap + ' between ' + name(before.e) + ' and ' + name(after.e));
          gaps.set(axis,gap);
        }
        // The distance between two neighbours of a row: their boxes, or their tracks when one of them is narrower
        // than its track and the box edge would add alignment slack to the gap.
        function between(before, after) {
          const columns = grids?.columns;
          if (columns) {
            const from = trackAt(columns, (before.left + before.right) / 2), to = trackAt(columns, (after.left + after.right) / 2);
            if (from >= 0 && to >= 0 && (before.right < columns[from][1] - .5 || after.left > columns[to][0] + .5))
              return to === from + 1 ? columns[to][0] - columns[from][1] : null;
          }
          return after.left - before.right;
        }
        rows.forEach((row,i) => {
          row.cells.sort((a,b) => a.left-b.left);
          const previous = rows[i-1];
          // The gap between two rows is free space when one side hands it out with an auto margin.
          const handedOut = i && (freeRow || previous.cells.some(box => auto(box.e,'bottom')) || row.cells.some(box => auto(box.e,'top')));
          // A separate caption and its field are one group, distinct from the gap to the next field. A dialog keeps 16 px above its
          // footer and 8 px under its title, so the gap above the footer is none of its rows'.
          if (i && !handedOut) {
            const above = row.top - previous.bottom;
            if (!parent.matches('.dialog-content') || !row.cells[0].e.matches('.dialog-footer'))
              measure(previous.cells.every(box => box.caption) ? 'caption' : 'row',above,previous.cells.at(-1),row.cells[0]);
            else if (Math.abs(above - 16) >= .5) report(parent, 'footer gap', above);
          }
          row.cells.forEach((box,j) => {
            const before = row.cells[j-1];
            const free = j && (freeColumn || auto(before.e,'right') || auto(box.e,'left'));
            if (j && !free) {
              const gap = between(before, box);
              if (gap !== null) measure('column',gap,before,box);
            }
            if (!owner) return;
            const margin = side => Math.abs(parseFloat(style(box.e)[sides[side][0].replace(/-(\w)/g, (_,c) => c.toUpperCase())])) > .5 && !auto(box.e, side);
            const faces = j < row.cells.length-1 && !(freeColumn || auto(box.e,'right') || auto(row.cells[j+1].e,'left'));
            if ((i && !handedOut && margin('top')) || (i < rows.length-1 && !(freeRow || auto(box.e,'bottom') || rows[i+1].cells.some(next => auto(next.e,'top'))) && margin('bottom')) ||
                (j && !free && margin('left')) || (faces && margin('right')))
              report(box.e, 'child margin adds to the gap', style(box.e).margin);
          });
        });
      } });
    },
    touching() {
      const containers = 'form,fieldset,dialog,[role=dialog]';
      const fields = 'label,fieldset,.form-grid,.select-caption-stack,input,textarea,.ui-date,.ui-select';
      // The blocks of a card, of a page root and of a section, whatever they are.
      const boxed = '.card,main > div,section';
      inFlow(() => {
        for (const parent of all(`${containers},:is(${containers}) *,:has(> .actions, > label),${boxed}`)) {
          if (parent.matches('label,table,thead,tbody,tr,select,.ui-date,.ui-select')) continue;
          const inside = parent.closest(containers);
          const blocks = laidOut(parent).filter(e => visible(e) && rect(e).height &&
            !e.matches('.ui-select-carrier,.ui-date-carrier') &&
            style(e).display !== 'inline' && !['absolute','fixed'].includes(style(e).position));
          for (let i=1;i<blocks.length;i++) {
            const prev=blocks[i-1], next=blocks[i], a=rect(prev), b=rect(next);
            const field = inside || next.matches(fields + ',.actions,.form-actions') || prev.matches(fields);
            if (!field && !parent.matches(boxed)) continue;
            // A separate caption and its control are one field. The captions check owns their 6px gap.
            if (prev.matches('label,legend') && next.matches('input,textarea,.ui-date,.ui-select')) continue;
            // Beside a field or an action group two blocks keep 8 px; two other blocks keep at least the smallest step of the scale.
            if (a.right>b.left && b.right>a.left && b.top>=a.top && b.top-a.bottom<(field ? 8 : 6))
              fail(next,'block '+prev.innerText.slice(0,20)+' to '+next.innerText.slice(0,20),b.top-a.bottom);
          }
        }
        // A badge keeps 4 px from the text or the badge beside it on its line; the spaces around the text are not part of it.
        for (const badge of all('.badge')) {
          if (['absolute','fixed'].includes(style(badge).position)) continue;
          const box = rect(badge);
          for (const side of ['previousSibling', 'nextSibling']) {
            let other = badge[side];
            while (other && (other.nodeType === 3 ? !other.textContent.trim() : other.nodeType !== 1 || !drawn(other))) other = other[side];
            if (!other) continue;
            const boxes = other.nodeType === 3 ? glyphs(other) : [...measured(other).getClientRects()];
            const near = side === 'previousSibling' ? boxes.at(-1) : boxes[0];
            if (!near || Math.min(box.bottom, near.bottom) - Math.max(box.top, near.top) <= 2) continue;
            const gap = Math.max(box.left - near.right, near.left - box.right);
            if (gap < 3.95) fail(badge, 'badge beside ' + other.textContent.trim().slice(0,20), gap);
          }
        }
        for (const e of all('.ui-notice .ui-notice')) fail(e, 'notice in a notice', e.innerText.slice(0,40));
        // Inline links may occupy several disjoint line fragments.
        // For targets in different panes only the painted portions can touch.
        // Within a pane keep testing even the rows below the fold.
        const boxes = interactive.map(e => {
          let pane = e.parentElement;
          while (pane && !scrolls(pane, 'overflowY')) pane = pane.parentElement;
          const full = [...e.getClientRects()];
          const clipped = pane ? full.map(r => ({
            left:r.left, right:r.right, top:Math.max(r.top,rect(pane).top), bottom:Math.min(r.bottom,rect(pane).bottom)
          })).filter(r => r.bottom > r.top) : full;
          return {pane,full,clipped};
        });
        interactive.forEach((e,i) => {
          for (let j=0;j<i;j++) {
            const other=interactive[j];
            const composite = e.closest('.ui-select,.ui-date');
            if (scope(e)!==scope(other) || (composite && composite.contains(other))) continue;
            if (other.contains(e) || e.contains(other)) continue;
            const view = boxes[i].pane === boxes[j].pane ? 'full' : 'clipped';
            for (const a of boxes[i][view]) for (const b of boxes[j][view]) {
              const x=Math.max(a.left-b.right,b.left-a.right), y=Math.max(a.top-b.bottom,b.top-a.bottom);
              if ((x<0 && y<8) || (y<0 && x<8))
                fail(e,'gap '+(e.innerText || e.placeholder)+' to '+(other.innerText || other.placeholder || other.localName),Math.max(x,y));
            }
          }
        });
        // The heading of a stacked cell is its ::before (ui/table.css): no element holds its box, so the pair test above never
        // sees a control that lies over it. Nothing inside the cell may reach into the heading's box.
        for (const cell of all('td')) {
          const heading = getComputedStyle(cell, '::before');
          if (heading.content === 'none' || heading.display !== 'block') continue;
          const box = rect(cell), own = style(cell);
          const left = box.left + parseFloat(own.borderLeftWidth) + parseFloat(own.paddingLeft);
          const top = box.top + parseFloat(own.borderTopWidth) + parseFloat(own.paddingTop);
          const right = left + parseFloat(heading.width), bottom = top + parseFloat(heading.height);
          for (const inner of cell.querySelectorAll('*')) {
            const r = rect(inner);
            if (visible(inner) && r.left < right - 1 && r.right > left + 1 && r.top < bottom - 1 && r.bottom > top + 1)
              fail(inner, 'covers the heading', heading.content);
          }
        }
      });
    },
    columns() {
      // The rows of one list start every column at the same x, and a header label stands over its values. A row is a grid whose cells
      // stand side by side. The rows of a list are consecutive rows of one kind (the same tag and classes) with one box and one number
      // of cells; the row just before them with that box and number is their header. A row that sizes its columns from its own longest
      // word (a grid of its own, not a subgrid of the list's) zig-zags.
      const sets = new Map();
      for (const row of all('*')) {
        if (!/grid/.test(style(row).display)) continue;
        const cells = laidOut(row).filter(c => visible(c) && !/^(?:absolute|fixed)$/.test(style(c).position) && rect(c).width);
        if (cells.length < 2) continue;
        const first = rect(cells[0]);
        if (cells.some(c => rect(c).top >= first.bottom || rect(c).bottom <= first.top)) continue;
        const box = rect(row);
        const key = [cells.length, Math.round(box.left), Math.round(box.right)].join();
        if (!sets.has(key)) sets.set(key, []);
        sets.get(key).push({row, cells, kind: row.localName + '.' + [...row.classList].sort().join('.')});
      }
      // A cell that is centred or pushed to the end of its track has no start to compare.
      const atStart = (row, cell) => /^(?:normal|stretch|start|left|self-start|flex-start)$/.test(style(cell).justifySelf === 'auto' ? style(row).justifyItems : style(cell).justifySelf);
      for (const rows of sets.values()) {
        for (let from = 0, to; from < rows.length; from = to) {
          for (to = from + 1; to < rows.length && rows[to].kind === rows[from].kind; to++);
          if (to - from < 2) continue;
          const list = rows.slice(Math.max(from - 1, 0), to);
          list[0].cells.forEach((_, index) => {
            const starts = list.filter(r => atStart(r.row, r.cells[index])).map(r => ({row: r.row, x: rect(r.cells[index]).left}));
            for (const {row, x} of starts.slice(1)) {
              if (Math.abs(x - starts[0].x) > 1)
                fail(row, 'column ' + (index + 1) + ' starts at', x.toFixed(1) + ' but at ' + starts[0].x.toFixed(1) + ' in ' + starts[0].row.innerText.replace(/\s+/g, ' ').slice(0, 30));
            }
          });
        }
      }
    },
    direction() {
      // An amount with a direction is the word and the unsigned amount (owner decision on #1401): „Guthaben 144,60 €“, „Rückstand
      // 100,00 €“, „Nachzahlung 2.730,00 €“, „Offen 1.900,00 €“. A minus beside such a word says the direction twice, and the
      // amount may no longer be read as a credit; the word in brackets behind the amount („-600,00 € (Guthaben)“) says it in a
      // second place. Two readings, both kept: a line or a cell as it is drawn (`innerText`), and every element by its own text.
      const word = /\b(?:Guthaben|Nachzahlung|Rückstand|Nachschuss)\b/;
      const signed = /(?:^|[^\d.,])[-\u2212\u2013]\s?\d[\d.]*,\d{2}\s*€/;
      // The word in brackets stands behind an amount; a label that names a term („Hauptforderung (Rückstand)“) is no direction.
      const bracket = /\d,\d{2}\s*€\s*\(\s*(?:Guthaben|Nachzahlung|Rückstand|Nachschuss)\s*\)/;
      const both = e => word.test(e.innerText) && signed.test(e.innerText);
      // A row of data cells is read cell by cell: a neutral figure of one cell (a running balance) keeps its sign beside the
      // direction word of another. A row with a row header and a `dl > div` is one fact and is read whole.
      const whole = e => !e.matches('tr') || e.querySelector('th');
      for (const e of all('tr,li,td,th,dt,dd,p,span,a,strong,small,label,h1,h2,h3,h4,dl > div,.badge')) {
        if (bracket.test(e.innerText) && ![...e.children].some(child => bracket.test(child.innerText)))
          fail(e,'direction in brackets',e.innerText.slice(0,60));
        if (whole(e) && both(e) && ![...e.children].some(both)) fail(e,'minus beside a direction word',e.innerText.slice(0,60));
      }
      // In a definition list without row wrappers the term says the direction and its value the amount.
      for (const value of all('dl > dd')) {
        let term = value.previousElementSibling;
        while (term?.matches('dd')) term = term.previousElementSibling;
        if (term?.matches('dt') && word.test(term.innerText) && signed.test(value.innerText))
          fail(value,'minus beside a direction word',(term.innerText + ' ' + value.innerText).slice(0,60));
      }
      // Every element is read by its own text; a cell, a definition, a line or an amount also by the text of its parts
      // („Rückstand“ and the amount may stand in two spans).
      const signedAmount = /[-\u2212\u2013]\s?\d{1,3}(?:\.\d{3})*,\d{2}\s*€/;
      const beside = /(?:Offen|Guthaben|Rückstand|Nachzahlung)[:\s]*[-\u2212\u2013]\s?\d/;
      for (const e of elements) {
        const own = e.matches('td, th, dd, li, p, .amount, output') ? e.textContent : text(e);
        if ((signedAmount.test(own) && /Guthaben|Rückstand|Nachzahlung/.test(own)) || beside.test(own)) fail(e, 'minus beside a direction word', own.trim().slice(0, 40));
      }
    },
    sticky() {
      // A bar that sticks to the bottom of its page never covers the control the keyboard has just focused: the focus
      // scrolls it clear (scroll-margin on the control, scroll-padding on the page).
      // Behind a modal dialog the page is inert: focus does not scroll it, and nobody reaches it.
      if (document.querySelector('dialog[open],[role=dialog]')) return;
      const bars = all('*').filter(e => style(e).position === 'sticky' && style(e).bottom !== 'auto' && rect(e).height);
      for (const bar of bars) {
        let pane = bar.parentElement;
        while (pane && !scrolls(pane, 'overflowY')) pane = pane.parentElement;
        pane ??= document.scrollingElement;
        const top = pane.scrollTop;
        for (const e of interactive) {
          if (bar.contains(e) || !pane.contains(e) || e.matches(':disabled')) continue;
          e.focus();
          const a = rect(e), b = rect(bar);
          if (a.bottom > b.top + .5 && a.top < b.bottom - .5 && a.right > b.left && a.left < b.right)
            fail(e,'under the sticky bar ' + (e.getAttribute('aria-label') || e.innerText).slice(0,40),[a.top,a.bottom,b.top,'margin '+style(e).scrollMarginBottom,'bar '+b.height]);
        }
        pane.scrollTop = top;
        document.activeElement?.blur();
      }
    },
    textsize() {
      for (const e of elements) if ((text(e) || e.matches('input,textarea,select')) && parseFloat(style(e).fontSize)<14)
        fail(e,'fontSize',style(e).fontSize);
    },
    codes() {
      for (const e of elements) if (/\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/.test(text(e)) ||
        (e.matches('td,th,.badge') && /^(MIET|MISCH|WOHNUNG|GEWERBE|STELLPLATZ|MANUAL|active)$/.test(e.innerText.trim())))
        fail(e,'code',e.innerText);
      // No review marker for developers, and no id where a name belongs: in a heading, a link or a message. A user's own text stands
      // there too and may hold an id, so only what the software writes itself is judged: an id that opens the heading, link or
      // message (nothing names the record), or one right after the software's word for a record („Contact <id>“, once the label of
      // a contact's data domain). Not seen: an id behind any other word or outside these three places. A user's text of one of
      // these two forms cannot be told from the software's and fails.
      for (const e of elements) if (/\[§|fachlich\]/.test(text(e))) fail(e,'review marker',text(e));
      const id = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-/i;
      const unnamed = /(?:^|\b(?:Contact|Kontakt|Person|Objekt|Einheit|Mietvertrag|Beleg|Dokument|Abrechnung|Konto|Bankkonto|Zahlung|Datenbereich|Benutzer|Mieter|Eigentümer) )[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-/;
      const places = new Set(elements.filter(e => id.test(text(e))).map(e => e.closest('h1,h2,h3,h4,a,.ui-notice')).filter(Boolean));
      for (const e of places) if (unnamed.test(e.innerText.replace(/\s+/g,' ').trim())) fail(e,'id instead of a name',e.innerText);
    },
    decimals() {
      // A dot decimal before its unit (`0.05 USD`, `0.125 USD`). Dots are German grouping only between groups of three digits after
      // one to three digits that do not start with 0 (`1.234 USD`).
      const grouped = /^[1-9]\d{0,2}(?:\.\d{3})+$/;
      for (const e of elements) if (/\d+\.\d{2}\s+(?:m²|%|€)/.test(text(e))
          || [...text(e).matchAll(/(?<![\d.])(\d+(?:\.\d+)+)\s+USD/g)].some(match => !grouped.test(match[1])))
        fail(e,'decimal',text(e));
    },
    footer() {
      // A button group inside a notice is the notice's own action (the export offered by the deletion dialog), not the footer.
      // In a dialog with a footer of its own, a group in the content (a button that adds a row) belongs to the fields.
      for (const e of all(':is(dialog,[role=dialog]) :is(footer,.dialog-footer,.actions)').filter(e => !e.closest('.ui-notice')
          && (e.matches('footer,.dialog-footer') || !e.closest('dialog,[role=dialog]').querySelector('footer,.dialog-footer'))))
        if (!e.querySelector('button')?.matches('.btn--primary')) fail(e,'first button',e.querySelector('button')?.className);
    }
  };
  for (name of names) checks[name]();
  return {failures, debt};
}""".replace("PREVIEW_DEBT", json.dumps(PREVIEW))


async def audit(page, names):
    await page.evaluate("document.fonts.ready")
    result = await page.evaluate(AUDIT, re.split(r"[, ]+", names.strip()))
    for item in result["debt"]:
        print(f"Design debt {page.url} (frontend/src/pages or components): {item}")
    return result["failures"]


@then(parsers.parse('the page passes the design checks "{names}"'))
@browser_step
async def check_page(browser_world, names):
    page = browser_world.page
    failures = await audit(page, names)
    assert not failures, f"{page.url}\n" + "\n".join(failures)


async def capture(page, name):
    if os.getenv("VERWALINO_CAPTURE_DESIGN") == "1":
        CAPTURES.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=CAPTURES / f"{name}-{page.viewport_size['width']}.png", full_page=True)


@when(parsers.parse("the foundation is opened at {width:d} pixels"))
@browser_step
async def foundation_viewport(browser_world, width):
    page = browser_world.page
    height = 800 if width == 360 else 900
    await page.set_viewport_size({"width": width, "height": height})
    if width == 360:
        # Keep the shared browser fixture's local-only routing, trace and German locale.
        session = await page.context.new_cdp_session(page)
        await session.send("Emulation.setDeviceMetricsOverride", {
            "width": width, "height": height, "mobile": True, "deviceScaleFactor": 1,
        })
        await session.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    await browser_world.visit("/")
    await page.locator(".app-topbar").wait_for()


@when(parsers.parse('the foundation screen "{screen}" is displayed'))
@browser_step
async def foundation_screen(browser_world, screen):
    page = browser_world.page
    data = browser_world.world.data
    if screen == "loading":
        # Last navigation in this context. Keep the initial session probe pending.
        await page.add_init_script("""{
          const original = window.fetch;
          window.fetch = (url, init) => String(url).endsWith('/api/auth/session')
            ? new Promise(() => {}) : original.call(window, url, init);
        }""")
        await page.goto("/", wait_until="domcontentloaded")
        await expect(page.get_by_role("status")).to_have_text("Lade…")
        await capture(page, screen)
        return
    if screen == "drawer":
        await page.locator(".app-menu-button").click()
        await page.locator(".navigation-drawer").wait_for()
        await capture(page, screen)
        return
    if screen == "list-error":
        await page.route("**/api/properties/page*", lambda route: route.fulfill(status=500, json={"detail": "Interner Serverfehler"}))
        await browser_world.visit("/objekte")
        await page.get_by_role("alert").filter(has_text="Interner Serverfehler").wait_for()
    elif screen in ("Passwort ändern", "Benutzer bearbeiten", "Aufgabe anlegen"):
        await page.get_by_role("button", name=screen, exact=True).first.click()
        dialog = page.get_by_role("dialog", name=screen, exact=True)
        await expect(dialog).to_be_visible()
        if screen == "Passwort ändern":
            top = (await dialog.bounding_box())["y"]
            await dialog.locator("#old-password").fill("Incorrect-example-1493!")
            for field in ("new-password", "confirm-password"):
                await dialog.locator("#" + field).fill("New-example-1493!Long")
            await dialog.get_by_role("button", name=screen, exact=True).click()
            await expect(dialog.get_by_text("Altes Passwort ist falsch.")).to_be_visible()
            assert (await dialog.bounding_box())["y"] == top
    else:
        path = screen.replace(":property", data["property"]["id"]).replace(":account", data["account"]["id"])
        if path == "/login":
            await page.context.clear_cookies()
        await browser_world.visit(path)
        await page.locator(".public-auth" if path in ("/login", "/passwort-vergessen") else ".app-topbar").wait_for()
        await page.wait_for_load_state("networkidle")
        if path == "/login":
            await page.locator("#login-email").fill("foundation@example.invalid")
            await page.locator("#login-password").fill("Wrong-password-1493!")
            await page.locator('button[type="submit"]').click()
            await page.locator(".public-auth [role=alert]").wait_for()
    await capture(page, re.sub(r"[^\w-]+", "-", screen.lower()).strip("-") or "heute")


def foundation_routes():
    """Follow the router's path literals, including relative children and public flows."""
    source = Path(__file__).resolve().parents[4] / "frontend/src"
    app = (source / "App.tsx").read_text()
    parents = [""]
    routes = []
    # A multiline declaration or two routes on one line must never disappear silently.
    declarations = re.findall(r"<Route\b", app)
    lines = app.splitlines()
    assert len(declarations) == sum("<Route " in line for line in lines), "Unparsed Route declaration"
    for line in lines:
        if "</Route>" in line:
            parents.pop()
        if "<Route " not in line or "<Route index " in line:
            continue
        match = re.search(r'<Route path="([^"]+)"', line)
        assert match, f"Unparsed route: {line}"
        path = match[1]
        if path == "*":
            continue  # Redirect to another audited screen.
        path = path if path.startswith("/") else f"{parents[-1]}/{path}"
        routes.append(path)
        if not line.rstrip().endswith("/>"):
            parents.append(path)
    assert parents == [""] and "/" in routes
    public = (source / "auth/publicAuthPaths.ts").read_text()
    return routes + ["/login", *re.findall(r'pathname === "([^"]+)"', public)]


# The routes of group P6 that have no parameter.
P6_ROUTES = (
    "/einstellungen", "/users", "/berechtigungen", "/berechtigungen/teamrechte", "/berechtigungen/bestand", "/berechtigungen/pruefungen",
    "/berechtigungen/pruefungen/quellen", "/berechtigungen/pruefungen/mahnungen", "/berechtigungen/pruefungen/mandate",
    "/kontaktdaten-rechte", "/gebaeudedaten-rechte", "/altquellen", "/seitenauszuege",
)

# The public sign-in pages of group P6: the entry gates are mocked by `route_checks`; a token page opens with a made-up token that the page
# moves into its tab's storage, so the form of the page (not the "link invalid" answer of the server) is audited.
P6_PUBLIC = (
    "/login", "/signup", "/signup/confirm", "/setup", "/zweiter-faktor",
    "/passwort-vergessen", "/passwort-zuruecksetzen", "/einladung",
)
P6_QUERY = {"/passwort-zuruecksetzen": "?token=design-walk-token", "/einladung": "?token=design-walk-token"}

# The parameter routes of group P6 that another family owns in the coverage table below; the P6 walk visits them too.
P6_SHARED = {
    "/berechtigungen/teamrechte/:scopeId": "scope", "/kontaktdaten-rechte/:domainId": "domain",
    "/gebaeudedaten-rechte/:domainId": "source_domain", "/berechtigungen/pruefungen/quellen/:reviewId": "source_review",
}

# Each parameter is resolved from its own scenario, including the three distinct run IDs.
FAMILIES = {
    "work": {
        "/mandate/:mandateId": "mandate", "/objekte/:propertyId": "property",
        "/objekte/:propertyId/wissen": "property", "/objekte/:propertyId/teilungserklaerung/import": "property",
        "/objekte/:propertyId/einheiten/:unitId": "unit", "/personen/:personId": "person",
        "/bankkonten/:id/umsaetze": "account", "/berechtigungen/:scopeId": "scope",
        "/berechtigungen/teamrechte/:scopeId": "scope",
        "/kontaktdaten-rechte/:domainId": "domain", "/zahlungen/:paymentId": "payment",
    },
    "p5": {
        "/versammlungen/:meetingId": "register_meeting", "/wirtschaftsplaene/:planId": "plan",
    },
    # Group P6 (#1519): the record behind every parameter of the settings, permission, data-domain and source pages.
    "p6": {"/altquellen/:reviewId": "classification_review"},
    "reminders": {"/mahnungen/:dunningId": "notice"},
    "declaration": {"/teilungserklaerung/import/:importId/review": "declaration_import"},
    "settlement": {"/abrechnungen/:runId": "draft"},
    "weg": {"/weg-abrechnungen/:runId": "original"},
    "asset report": {"/vermoegensberichte/:runId": "recipient_report"},
    "sources": {
        "/teilungserklaerung/import/:importId": "source_draft", "/gebaeudedaten-rechte/:domainId": "source_domain",
        "/berechtigungen/pruefungen/quellen/:reviewId": "source_review", "/quellenfreigaben/:reviewId": "source_review",
    },
    "costs": {"/kosten/:entryId": "cost", "/belege/:docId": "receipt"},
    "review": {
        "/klaerungsfaelle/:caseId": "case", "/zuordnungen/:versionId": "mapping",
        "/posteingang/belege/:documentRefId": "ref",
    },
    "inbox": {"/posteingang/:batchId": "batch"},
}
# Routes without a record to walk: a path with a parameter that no scenario can fill is listed here with its group and is visited with a
# made-up ID, where the page has to say that the record does not exist. Every route has a record now.
EXEMPT: dict[str, str] = {}


@given("declaration imports are configured for the design records")
def design_imports(configured_ai):
    """Enable fixture uploads without running an extraction worker."""


@given("the WEG has a previous owner and a correction draft")
def weg_records(world):
    from tests.bdd.steps.browser_setup import create
    from tests.bdd.steps.weg_correction_draft_discard import begin_correction
    weg = world.data["weg"]
    create(world, "/api/ownership", {
        "unit_id": weg["u1"], "owner_profile_id": weg["owner_b"],
        "valid_from": "1998-01-01", "valid_to": "1999-12-31",
    })
    response = begin_correction(world)
    assert response.status_code == 201, world.describe_response()
    world.data["correction"] = response.json()


@given("the work records include a payment and a plan")
def work_records(world):
    from tests.bdd.steps.browser_setup import create
    data = world.data
    for title in ("Zählerstand prüfen", "Beleg prüfen"):
        create(world, "/api/tasks", {
            "property_id": data["property"]["id"], "title": title, "due_date": date.today().isoformat(),
        })
    data.update(unit=data["units"][0], person=str(data["people"][0].id))
    data["payment"] = create(world, "/api/payments", {
        "bank_account_id": data["account"]["id"], "lease_agreement_id": data["leases"][0]["id"],
        "tenant_profile_id": data["tenants"][0]["id"], "payment_type": "KALTMIETE", "direction": "IN",
        "amount": "700.00", "value_date": "2026-06-01", "period_year": 2026, "period_month": 6,
    })
    data["plan"] = create(world, "/api/economic-plans", {"property_id": data["register_property"], "plan_year": 2026})


@given("the browser administrator has an inbox property and accounting scope")
def browser_inbox_records(world, seed_data):
    # The worker fixture uses a different tenant from the signed-in browser.
    from tests.bdd.steps.inbox import prepare_reviewer
    prepare_reviewer(world, seed_data["user_a_admin_id"])


# Only reviewed, non-mutating openers may be clicked. Repeated names are distinct
# controls (for example the invitation and protocol editors on a meeting).
OPENERS = {
    "/abrechnungen": ["+ Neue Abrechnung", "BK-Sammellauf"],
    "/abrechnungen/:runId": ["Ändern", "Strukturierte Eingaben anzeigen", "Freigegebene Belege auswählen"],
    "/aufgaben": ["Aufgabe anlegen", "Bearbeiten"],
    "/bankkonten": ["+ Neues Bankkonto", "Bankkonto bearbeiten", "Bankkonto beenden", "Bankkonto reaktivieren", "Abrechnungskreis zuordnen"],
    "/bankkonten/:id/umsaetze": ["Kontoauszug importieren"],
    "/berechtigungen/:scopeId": ["Altzahlungen prüfen"],
    "/berechtigungen/teamrechte/:scopeId": ["Altzahlungen prüfen"],
    "/berichte": ["DATEV-Export öffnen"],
    "/briefe": ["Neue Vorlage"],
    "/belege/:docId": ["Integrität prüfen", "Kostenposition erstellen"],
    "/posteingang/belege/:documentRefId": ["Originalseiten ansehen"],
    "/kosten": ["+ Neue Kostenposition"],
    "/kosten/:entryId": ["Bearbeiten", "Korrektur erstellen", "Neue Korrektur erstellen"],
    "/mahnungen": ["+ Neue Mahnung"],
    "/mandate": ["Neues Mandat"],
    "/mandate/:mandateId": ["Mandat bearbeiten"],
    "/objekte": ["CSV-Stammdaten importieren", "+ Neues Objekt", "Bearbeiten"],
    "/objekte/:propertyId": ["Zähler anlegen", "+ Neue Einheit", "Bearbeiten", "Archivieren"],
    "/objekte/:propertyId/einheiten/:unitId": [
        "Archivieren",
        "Haushalt bearbeiten",
        "Zähler anlegen",
        "+ Eigentum",
        "+ Mietvertrag",
        "Bearbeiten / beenden",
        "Miete ändern ab …",
        "Staffelmiete anlegen",
        "Indexmiete berechnen",
        "Mietvertrag erstellen",
        "Übergabeprotokoll",
        "Korrigieren",
        "Eigentum beenden",
    ],
    "/offene-posten": ["Mahnlauf öffnen"],
    "/personen": ["+ Neue Person", "Bearbeiten"],
    "/personen/:personId": ["Bearbeiten", "Als Dienstleister kennzeichnen", "Archivieren"],
    "/teilungserklaerung/import/:importId/review": ["Übernahme vorbereiten"],
    "/users": ["Problem melden", "Benutzer bearbeiten", "Passwort zurücksetzen", "Zweiten Faktor zurücksetzen"],
    "/vermoegensberichte": ["+ Neuer Vermögensbericht"],
    "/versammlungen": ["+ Neue Versammlung"],
    "/versammlungen/:meetingId": ["Bearbeiten"],
    "/weg-abrechnungen": ["+ Neue WEG-Abrechnung"],
    "/weg-abrechnungen/:draft": [
        "Korrektur erfassen",
        "Freigegebene Belege auswählen",
        "Nachfolger des Wirtschaftsplans prüfen",
    ],
    "/wirtschaftsplaene": ["+ Neuer Wirtschaftsplan", "Plan aus Vorjahres-Ist"],
    "/wirtschaftsplaene/:planId": ["+ Position", "Freigegebene Belege auswählen", "Hausgeld buchen"],
    "/zahlungen": ["+ Neue Zahlung", "SEPA-Lastschrift öffnen"],
    "/zahlungen/:paymentId": ["Bearbeiten"],
}


# Navigation, retrieval, immediate mutations and confirmation prompts. Never
# infer safety from a verb: "Korrektur erstellen" can also write a new record.
OTHER_CONTROLS = {
    "/": ["Alle", "Meine Aufgaben", "Fristen"],
    "/abrechnungen": ["Details"],
    "/abrechnungen/:runId": ["Aus Zahlungen ableiten", "Berechnen", "Vorschau", "Finalisieren", "Entwurf löschen"],
    "/altquellen": ["Liste neu laden"],
    "/aufgaben": ["Erneut laden", "Erledigen", "Löschen"],
    # "Abrechnungskreis zuordnen" shows for every account without a scope, which earlier scenarios of a run leave behind.
    "/bankkonten": ["Umsätze", "Kontoauszug importieren"],
    "/bankkonten/:id/umsaetze": ["Zugeordnete Umsätze anzeigen", "Alle Umsätze anzeigen", "Aufteilen", "Ignorieren", "Vorschlag übernehmen"],
    "/belege": ["Details", "Freigegebene Seitenauszüge", "Hochladen"],
    "/belege/:docId": ["Dokument ansehen", "Version erstellen"],
    "/berechtigungen": ["Status und Bestand neu laden"],
    "/berechtigungen/:scopeId": ["Betriebsstatus neu laden", "Widerrufen"],
    "/berechtigungen/bestand": [
        "Zugriffsmodus erneut laden",
        "Bestand aktualisieren",
        "Budgetregel erneut laden",
        "Neuen Prüfstand erfassen",
        "Gespeicherte Prüfstände laden",
    ],
    "/berechtigungen/pruefungen": ["Liste neu laden", "Quarantäne neu laden"],
    "/berechtigungen/pruefungen/mahnungen": ["Quarantäne neu laden"],
    "/berechtigungen/pruefungen/mandate": ["Quarantäne neu laden"],
    "/berechtigungen/pruefungen/quellen": ["Liste neu laden"],
    "/berechtigungen/teamrechte": ["Betriebsstatus neu laden"],
    "/berechtigungen/teamrechte/:scopeId": ["Betriebsstatus neu laden", "Widerrufen"],
    "/einstellungen": ["Zweiten Faktor einrichten", "Modelle laden"],
    "/fristen": ["Erneut laden"],
    "/freigaben-vorbereiten": [
        "Zugriffsmodus erneut laden",
        "Bestand aktualisieren",
        "Budgetregel erneut laden",
        "Neuen Prüfstand erfassen",
        "Gespeicherte Prüfstände laden",
    ],
    "/gebaeudedaten-rechte/:domainId": ["Widerrufen"],
    "/kautionen": ["Zahlung erfassen", "Aktualisieren"],
    "/klaerungsfaelle": ["Fälle aktualisieren"],
    "/klaerungsfaelle/:caseId": ["Fall aktualisieren", "Abschlussprüfung aktualisieren"],
    "/kontaktdaten-rechte/:domainId": ["Widerrufen"],
    "/kosten": ["Details", "CSV herunterladen"],
    "/kosten/:entryId": ["Ansehen", "Bestätigen", "Verwerfen"],
    "/mahnquarantaene": ["Quarantäne neu laden"],
    "/mahnungen": ["Details"],
    "/mahnungen/:dunningId": ["Erneut laden", "Entwurf verwerfen", "Mahnung ausgeben"],
    "/mandate": ["Öffnen"],
    "/mandate/:mandateId": ["Öffnen", "Unterlagen neu laden"],
    "/mandatsquarantaene": ["Quarantäne neu laden"],
    "/mietkonto": ["Abrufen"],
    "/objekte": ["Teilungserklärung importieren", "Objekt öffnen"],
    "/objekte/:propertyId": ["Zu den Einheiten", "Aufgabe anlegen", "Dokumente & Wissen öffnen", "Nachtrag oder Teilungserklärung einlesen", "Objekt löschen", "Öffnen"],
    "/objekte/:propertyId/einheiten/:unitId": [
        "Öffnen",
        "Aufgabe anlegen",
        "Einheit löschen",
        "Mietvertrag löschen",
        "Vertragsdokumente anzeigen",
    ],
    "/objekte/:propertyId/wissen": ["Verlauf anzeigen"],
    "/offene-posten": ["Zum Mietkonto", "Offene Posten laden"],
    "/personen/:personId": [
        "Öffnen",
        "Person löschen",
        "Als Eigentümer kennzeichnen",
        "Löschung beantragen (Art. 17)",
        "Anonymisieren",
        "Daten anzeigen (Art. 15)",
    ],
    "/posteingang": ["Klärungsfälle öffnen", "Stapel öffnen", "Liste aktualisieren"],
    "/posteingang/:batchId": ["Original herunterladen", "Belege und Vorschläge ansehen", "Stand aktualisieren"],
    "/posteingang/belege/:documentRefId": [
        "Belege aktualisieren", "Aufteilung aktualisieren", "Original zur Prüfung öffnen",
        "Aufteilung abbrechen", "Vorschläge aktualisieren", "Zuordnung aktualisieren",
        "Zuordnungshinweise aktualisieren", "Feldprüfungen aktualisieren", "Vergleiche aktualisieren",
        "Kontextprüfungen aktualisieren", "Aufteilungen aktualisieren", "Behandlung aktualisieren",
        "Übernahme aktualisieren", "Auszüge neu laden",
    ],
    "/quellenfreigaben": ["Liste neu laden"],
    "/teilungserklaerung/import/:importId": ["Import starten"],
    "/teilungserklaerung/import/:importId/review": [
        "Akzeptieren",
        "Korrektur speichern",
        "Klärung anfordern",
        "Ablehnen",
    ],
    "/users": ["Daten exportieren", "Organisation löschen"],
    "/vermoegensberichte": ["Details"],
    "/vermoegensberichte/:runId": ["PDF herunterladen"],
    "/versammlungen": ["Details"],
    "/versammlungen/:meetingId": [
        "Versandhistorie neu laden",
        "In Beschluss-Sammlung",
        "Einladung als PDF",
        "Niederschrift-PDF",
    ],
    "/weg-abrechnungen": ["Details"],
    "/weg-abrechnungen/:draft": ["Entwurf löschen", "Aus Zahlenstand übernehmen", "Berechnen", "Finalisieren"],
    "/weg-abrechnungen/:runId": ["Rücklage des Objekts", "PDF herunterladen"],
    "/wirtschaftsplaene": ["Details", "Abbrechen"],
    "/wirtschaftsplaene/:planId": ["Berechnen", "Finalisieren", "PDF herunterladen", "Korrektur erstellen"],
    "/zahlungen": ["Details", "CSV herunterladen"],
    "/zahlungen/:paymentId": ["Buchen", "Entwurf verwerfen"],
    "/zuordnungen/:versionId": ["Zuordnung neu laden"],
    "/zweiter-faktor": ["Zweiten Faktor einrichten"],
}



DISCLOSURES = {
    "Mahneinstellungen", "CSV-Kopfzeile anzeigen", "Original identifizieren",
    "Abrechnungskreis wählen", "Gewählter Abrechnungskreis", "Prüfkennung", "Prüfkennung anzeigen",
    "Zuordnungen und Freigabekennungen", "Weitere Bereiche", "Übersicht", "Stammdaten",
    "Kosten & Belege", "Abrechnungen", "WEG", "Versammlungen", "Zahlungen", "Verwaltung",
    "Persönlich", "Erweitert", "Weiteren Seitenbereich anlegen",
}


async def disclosure_checks(page, checks, selector):
    failures = []
    opened = []
    names = []
    closed = "items => items.some(s => !s.parentElement.open && s.checkVisibility() && !s.closest('[aria-hidden=true]'))"
    # DOM order exposes nested summaries after their parent opens. A second pass opens those that opening only just rendered.
    for depth in range(2):
        if depth and not (opened and await page.locator(selector).evaluate_all(closed)):
            break
        for summary in await page.locator(selector).all():
            if not await summary.is_visible() or await summary.evaluate("s => s.parentElement.open || !!s.closest('[aria-hidden=true]')"):
                continue
            name = (await summary.inner_text()).strip()
            if name not in DISCLOSURES:
                if (failure := f"unclassified control {name!r}") not in failures:
                    failures.append(failure)
                continue
            # A handle, not the nth summary: what opening renders shifts the positions of those that follow.
            element = await summary.element_handle()
            await element.click()
            opened.append(element)
            names.append(name)
    if opened:
        context = ", ".join(names)
        failures.extend(f"{context}: {item}" for item in await audit(page, checks))
        for summary in reversed(opened):
            await summary.evaluate("s => s.parentElement.open = false")
    return failures


async def opened_checks(page, pattern, checks):
    # Close the navigation overlay before clicking disclosures in the page beneath it.
    # The navigation menu uses the same checks as the foundation drawer scenario.
    failures = await disclosure_checks(page, "font colour radius height apierror textsize", ".app-navigation details > summary")
    failures.extend(await disclosure_checks(page, checks, "details > summary:not(.app-navigation summary)"))
    buttons = page.get_by_role("button").and_(page.locator("button:enabled, [role=button]:not(:disabled)"))
    candidates = buttons.or_(page.locator("a.btn")).filter(visible=True)
    names = await candidates.evaluate_all("""controls => controls
        .filter(b => !(b.form && b.type === 'submit') && !b.matches('[aria-disabled=true]'))
        .map(b => b.getAttribute('aria-label') || b.innerText.trim() || b.title)""")
    actions = []
    for position, name in enumerate(names):
        if name in OPENERS.get(pattern, []) or name in {"Passwort ändern", "Kalender öffnen"}:
            actions.append((name, names[:position].count(name)))
        elif name in OTHER_CONTROLS.get(pattern, []) or name in {
            "Abmelden", "Navigation umschalten",
            # Appends the next page of a long list (components/ListSearch.tsx). It stands on any list that the earlier
            # scenarios of a run filled beyond one page, and opens nothing.
            "Weitere laden",
            # The tabs of the permission area (which the legacy routes redirect to) are links to sibling pages, no action.
            "Übersicht", "Teamrechte", "Bestand prüfen", "Offene Prüfungen",
        }:
            continue
        elif pattern == "/bankkonten/:id/umsaetze" and name.startswith("Umsatz prüfen: "):
            continue  # The bank review scenario opens the transaction and its split dialog.
        elif pattern == "/objekte/:propertyId" and name.startswith("Eigentümer zuweisen, Einheit "):
            continue
        elif pattern == "/" and name.startswith(("Akte öffnen: ", "Erledigen: ")):
            continue
        elif pattern == "/teilungserklaerung/import/:importId/review" and re.fullmatch(r"Sichere Vorschläge akzeptieren \(\d+\)", name):
            continue  # Writes decisions for the selected proposals.
        elif pattern == "/teilungserklaerung/import/:importId/review" and re.match(r"Quelle auf Seite [0-9]+: ", name):
            continue  # Opens the original PDF in a frame.
        elif pattern == "/weg-abrechnungen/:runId" and re.match(r"Einheit [0-9]+ · ", name):
            continue
        else:
            failures.append(f"unclassified control {name!r}")
    for index, (name, occurrence) in enumerate(actions):
        if index and actions[index - 1][0] not in {"Passwort ändern", "Kalender öffnen"}:
            await page.reload(wait_until="networkidle")
        named = page.get_by_role("button", name=name, exact=True).or_(page.get_by_role("link", name=name, exact=True))
        button = candidates.and_(named).nth(occurrence)
        assert not await button.evaluate("b => !!b.form && b.type === 'submit'")
        await button.click()
        await page.wait_for_load_state("networkidle")
        opened = checks
        if "rhythm" in checks and await page.locator(".dialog-content").count():
            opened += " dialog footer"
        failures.extend(f"{name} #{occurrence+1}: {item}" for item in await audit(page, opened))
        failures.extend(await disclosure_checks(page, checks, "details > summary:not(.app-navigation summary)"))
        if name == "CSV-Stammdaten importieren":
            csv = (
                b"kind;key;property_key;name;street;zip_code;city;management_type;number;area;heated_area;usage_type;"
                b"first_name;last_name;email;phone;company_name\n"
                b"property;P1;;Beispielobjekt;Musterweg 1;12345;Musterstadt;MIET;;;;;;;;;\n"
            )
            await page.get_by_label("CSV-Datei").set_input_files(
                {"name": "objekte.csv", "mimeType": "text/csv", "buffer": csv},
            )
            await page.get_by_role("button", name="Vorschau prüfen").click()
            await page.get_by_role("checkbox", name="Ich bestätige, dass die geprüften CSV-Zeilen").wait_for()
            failures.extend(f"Importvorschau: {item}" for item in await audit(page, checks if "rhythm" in checks else "overflow"))
        if name in {"Passwort ändern", "Kalender öffnen"}:
            await page.keyboard.press("Escape")
            await page.get_by_role("dialog").wait_for(state="hidden")
    return failures


@then(parsers.parse('the router paths of the "{family}" data pass the design checks "{names}"'))
@browser_step
async def route_checks(browser_world, family, names):
    page = browser_world.page
    data = browser_world.world.data
    failures = []
    # Only the entry gates need special sessions. Keep the seeded admin for work screens.
    gates = {
        "/setup": ("setup", {"required": True}),
        "/zweiter-faktor": ("auth/session", {"second_factor_enrolment_required": True}),
        "/login": ("auth/session", None),
        "/signup": ("meta", {"deployment_mode": "hosted"}),
        "/signup/confirm": ("meta", {"deployment_mode": "hosted"}),
    }
    if family == "payments":
        paths = {path: key for path, key in FAMILIES["work"].items() if key in {"account", "payment"}}
        paths.update(dict.fromkeys(("/bankkonten", "/zahlungen", "/mietkonto", "/offene-posten")))
    elif family == "reminders":
        data["notice"] = data["notice_url"].split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        paths = {"/mahnungen": None, **FAMILIES[family]}
    elif family == "master data":
        paths = {path: key for path, key in FAMILIES["work"].items()
                 if path.startswith(("/mandate/", "/personen/", "/objekte/"))}
        paths.update(dict.fromkeys(("/mandate", "/personen", "/objekte", "/kautionen", "/teilungserklaerung/import")))
    elif family == "declaration draft":
        draft = "/teilungserklaerung/import/:importId"
        paths = {draft: FAMILIES["sources"][draft]}
    elif family == "overview":
        paths = dict.fromkeys(("/", "/berichte", "/fristen", "/aufgaben", "/meldungen", "/briefe"))
    elif family == "ownership":
        paths = {}
    else:
        paths = dict(FAMILIES[family])
    if family == "p6":
        paths.update(P6_SHARED)
        paths.update(dict.fromkeys(P6_ROUTES))
        paths.update(dict.fromkeys(P6_PUBLIC))
    if family == "p5":
        paths.update(dict.fromkeys((
            "/wirtschaftsplaene", "/sonderumlagen", "/weg-abrechnungen",
            "/vermoegensberichte", "/versammlungen", "/beschluss-sammlung",
        )))
        paths.update(FAMILIES["weg"])
        paths.update(FAMILIES["asset report"])
        paths["/weg-abrechnungen/:draft"] = "correction"
    required = {
        "/": ".today-row",
        "/objekte/:propertyId/einheiten/:unitId": 'button:has-text("Staffelmiete anlegen")',
        "/weg-abrechnungen/:draft": '.weg-paid-owner input',
    }
    if family == "settlement":
        paths["/abrechnungen"] = None
        required["/abrechnungen"] = 'td .btn'
    if family == "asset report":
        paths["/vermoegensberichte"] = None
        required["/vermoegensberichte"] = "td .btn"
    unit = None
    if family in {"weg", "ownership"}:
        weg = data["weg"]
        unit = f"/objekte/{weg['property']}/einheiten/{weg['u1']}"
        paths[unit] = None
        required[unit] = 'td button:has-text("Eigentum beenden")'
        if family == "weg":
            paths["/weg-abrechnungen"] = None
            paths["/weg-abrechnungen/:draft"] = "correction"
    if family == "costs":
        paths.update(dict.fromkeys(["/kosten", "/belege"]))
    if family == "review":
        paths.update(FAMILIES["inbox"])
        paths.update(dict.fromkeys(["/posteingang", "/klaerungsfaelle"]))
    if family == "work":
        paths.update(FAMILIES["p5"])
        paths.update(FAMILIES["costs"])
        paths.update(dict.fromkeys(path for path in foundation_routes() if ":" not in path))
        paths.update(dict.fromkeys(EXEMPT))
    for pattern, key in paths.items():
        path = pattern
        if key:
            record = data[key]
            identifier = record["id"] if isinstance(record, dict) else record
            if ":unitId" in path:
                path = path.replace(":propertyId", data["property"]["id"])
            path = re.sub(r":\w+", str(identifier), path)
        elif pattern in EXEMPT:
            path = re.sub(r":\w+", "00000000-0000-4000-8000-000000000001", path)
        if family == "p6":
            path += P6_QUERY.get(pattern, "")
        if pattern in gates:
            endpoint, body = gates[pattern]
            await page.route(f"**/api/{endpoint}", lambda route: route.fulfill(
                status=200 if body else 401, json=body or {},
            ))
        try:
            await browser_world.visit(path)
            await page.wait_for_load_state("networkidle")
            await page.locator(".app-topbar, main h1").first.wait_for()
            public = pattern in gates or pattern in {"/passwort-vergessen", "/passwort-zuruecksetzen", "/einladung"}
            checks = names if "frame" in names.split() else names + " frame"
            if public:
                checks = " ".join(check for check in checks.split() if check != "frame")
            if pattern in EXEMPT:
                message = await page.locator(".app-main").inner_text()
                if not re.search("nicht gefunden|nicht geladen|nicht verfügbar|nicht mehr zugänglich|not found|existiert nicht", message, re.I):
                    failures.append(f"{pattern}: missing not-found state")
            elif pattern == "/meldungen":
                # A loaded notification list has only plain links or an explicit empty state.
                await expect(page.locator(".app-main .meldung-row").first.or_(
                    page.get_by_text("Keine Meldungen vorhanden.", exact=True),
                )).to_be_visible()
            elif "loaded" not in names.split():
                checks += " loaded"
            if pattern in required:
                await expect(page.locator(required[pattern]).first).to_be_visible()
            if pattern == unit:
                await expect(page.get_by_role("button", name="Korrigieren", exact=True)).to_have_count(2)
            failures.extend(f"{pattern}: {item}" for item in await audit(page, checks))
            if family in {"payments", "reminders"}:
                await capture(page, "p2-" + pattern.strip("/").replace("/", "-").replace(":", ""))
            route = "/objekte/:propertyId/einheiten/:unitId" if pattern == unit else pattern
            failures.extend(f"{pattern}: {item}" for item in await opened_checks(page, route, checks))
        finally:
            if pattern in gates:
                await page.unroute(f"**/api/{endpoint}")
    assert not failures, "\n".join(failures)
