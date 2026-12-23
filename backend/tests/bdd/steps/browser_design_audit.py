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

DEBT = Path(__file__).resolve().parents[4] / "frontend/src/lib/design-debt/retirement.json"
PREVIEW = json.loads(DEBT.read_text())["preview"]

AUDIT = r"""names => {
  const preview = PREVIEW_DEBT;
  const failures = [], debt = [];
  const visible = e => e.checkVisibility({opacityProperty:true, visibilityProperty:true})
    && e.getClientRects().length && !e.closest('.sr-only, [hidden], script, style, option');
  const all = selector => [...document.querySelectorAll(selector)].filter(visible);
  const elements = all("body, body *");
  const rect = e => e.getBoundingClientRect();
  const style = e => getComputedStyle(e);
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
  const interactive = all('button,.btn,[role=button],.today-quick-action,.app-topbar a,input:not([type=checkbox],[type=radio],[type=hidden]),textarea,select,summary')
    .filter(e => !e.matches('.ui-select-carrier,.ui-date-carrier'));
  const buttons = controls.filter(e => e.matches(button));
  const groups = new Map();
  for (const e of buttons) {
    if (!groups.has(e.parentElement)) groups.set(e.parentElement, []);
    groups.get(e.parentElement).push(e);
  }
  function content(e) {
    const range = document.createRange();
    range.selectNodeContents(e);
    return range.getBoundingClientRect();
  }
  const checks = {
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
      for (const e of controls) {
        const h = rect(e).height;
        if (h < 43.5 || (h > 44.5 && (!e.matches(button) || content(e).height <= parseFloat(style(e).lineHeight)+1)))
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
        if (mobile && e.parentElement.matches('.actions,.form-actions,.property-actions,.property-card-actions')) continue;
        if (r.width > Math.max(width,sum('minWidth'))+1) fail(e,'width',r.width);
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
          !parent.matches('.actions,.form-actions,.property-actions,.property-card-actions,.dialog-footer,.bank-review-actions,.select-caption-row,.select-caption-column'))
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
      for (const main of all('.app-main')) {
        const right = rect(main).left + main.clientWidth - parseFloat(style(main).paddingRight);
        const left = rect(main).left + parseFloat(style(main).paddingLeft);
        for (const e of all('.app-main *')) {
          const box = rect(e);
          if (box.right <= right+.5 && box.left >= left-.5) continue;
          if (e.closest('table')) debt.push('table overflow ' + e.localName);
          else fail(e,'bounds',[box.left,box.right,left,right]);
        }
      }
    },
    tablefit() {
      for (const e of all('table')) {
        if (rect(e).width > e.parentElement.clientWidth + .5) fail(e,'width',rect(e).width);
        for (let p=e.parentElement; p && !p.matches('.app-main, body'); p=p.parentElement)
          if (['auto','scroll'].includes(style(p).overflowX)) fail(p,'overflowX',style(p).overflowX);
      }
    },
    captions() {
      for (const field of all('input:not([type=hidden],[type=checkbox],[type=radio],[type=file]), textarea,.ui-select-trigger')) {
        const wrapper = field.closest('.ui-select,.ui-date') || field;
        const label = field.labels?.[0] || wrapper.closest('label');
        if (!label || !visible(label)) continue;
        const box = rect(field);
        const s = style(label);
        let bottom;
        if (!label.contains(wrapper)) {
          if (rect(label).right <= box.left && rect(label).bottom > box.top) continue;
          bottom = rect(label).bottom - parseFloat(s.paddingBottom) - parseFloat(s.borderBottomWidth);
        } else {
          // A grid's anonymous text item has a line box, unlike the glyphs in a Range.
          if (s.display === 'flex' && s.flexDirection === 'row' && rect(wrapper).left > rect(label).left) continue;
          const caption = [...label.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
          if (caption) {
            const span = document.createElement('span');
            caption.replaceWith(span);
            span.append(caption);
            bottom = rect(span).bottom;
            span.replaceWith(caption);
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
      for (const e of all('button,.btn,.badge,th,[role=tab],nav a,nav summary,.app-nav-link')) {
        const walker = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
        const range = document.createRange();
        for (let node; (node = walker.nextNode());) {
          for (const token of node.data.matchAll(/[\p{L}\p{M}\p{N}]+/gu)) {
            range.setStart(node, token.index);
            range.setEnd(node, token.index + token[0].length);
            const lines = [...range.getClientRects()].filter(r => r.width);
            if (lines.some(r => r.top > lines[0].top + 1)) fail(e,'split',token[0]);
          }
        }
      }
    },
    bounds() {
      if (!mobile) return;
      for (const cell of all('td[data-label]')) {
        if (style(cell).display === 'block' && cell.scrollHeight > cell.clientHeight + 1)
          fail(cell,'stacked cell height', [cell.scrollHeight,cell.clientHeight]);
      }
      for (const e of interactive) {
        const main = scope(e);
        const box = rect(e);
        const width = main.clientWidth - parseFloat(style(main).paddingInlineStart) - parseFloat(style(main).paddingInlineEnd);
        if (box.width > width + .5) fail(e,'control width',box.width);
        if (!e.matches('button,.btn,summary,.today-quick-action,.app-topbar a')) continue;
        const label = content(e);
        if (!label.width) continue;
        let left = 0, right = innerWidth;
        for (let p = e.parentElement; p; p = p.parentElement) {
          if (style(p).overflowX === 'visible') continue;
          left = Math.max(left, rect(p).left + p.clientLeft);
          right = Math.min(right, rect(p).left + p.clientLeft + p.clientWidth);
        }
        if (label.left < left-.5 || label.right > right+.5)
          fail(e,'label '+e.innerText.slice(0,32),[label.left,label.right,left,right]);
      }
    },
    touching() {
      const controls = interactive;
      const boxes = controls.map(rect);
      controls.forEach((e,i) => {
        for (let j=0;j<i;j++) {
          const other=controls[j], a=boxes[i], b=boxes[j];
          const composite = e.closest('.ui-select,.ui-date');
          if (scope(e)!==scope(other) || (composite && composite.contains(other))) continue;
          if (other.contains(e) || e.contains(other)) continue;
          const x=Math.max(a.left-b.right,b.left-a.right), y=Math.max(a.top-b.bottom,b.top-a.bottom);
          if ((x<0 && y<8) || (y<0 && x<8))
            fail(e,'gap '+(e.innerText || e.placeholder)+' to '+(other.innerText || other.placeholder || other.localName),Math.max(x,y));
        }
      });
    },
    textsize() {
      for (const e of elements) if ((text(e) || e.matches('input,textarea,select')) && parseFloat(style(e).fontSize)<14)
        fail(e,'fontSize',style(e).fontSize);
    },
    codes() {
      for (const e of elements) if (/\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b/.test(text(e)) ||
        (e.matches('td,th,.badge') && /^(MIET|MISCH|WOHNUNG|GEWERBE|STELLPLATZ|MANUAL|active)$/.test(e.innerText.trim())))
        fail(e,'code',e.innerText);
    },
    decimals() {
      for (const e of elements) if (/\d+\.\d{2}\s+(?:m²|%|€)/.test(text(e))) fail(e,'decimal',text(e));
    },
    footer() {
      for (const e of all(':is(dialog,[role=dialog]) :is(footer,.dialog-footer,.actions)'))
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
        await page.locator(".error-text").first.wait_for()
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
            await page.locator(".public-auth-message--alert").wait_for()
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


# Each parameter is resolved from its own scenario, including the three distinct run IDs.
FAMILIES = {
    "work": {
        "/mandate/:mandateId": "mandate", "/objekte/:propertyId": "property",
        "/objekte/:propertyId/wissen": "property", "/objekte/:propertyId/teilungserklaerung/import": "property",
        "/objekte/:propertyId/einheiten/:unitId": "unit", "/personen/:personId": "person",
        "/bankkonten/:id/umsaetze": "account", "/berechtigungen/:scopeId": "scope",
        "/berechtigungen/teamrechte/:scopeId": "scope", "/kosten/:entryId": "cost",
        "/belege/:docId": "receipt", "/versammlungen/:meetingId": "register_meeting",
        "/kontaktdaten-rechte/:domainId": "domain", "/zahlungen/:paymentId": "payment",
        "/wirtschaftsplaene/:planId": "plan",
    },
    "settlement": {"/abrechnungen/:runId": "draft"},
    "weg": {"/weg-abrechnungen/:runId": "original"},
    "asset report": {"/vermoegensberichte/:runId": "recipient_report"},
    "sources": {
        "/teilungserklaerung/import/:importId": "source_draft", "/gebaeudedaten-rechte/:domainId": "source_domain",
        "/berechtigungen/pruefungen/quellen/:reviewId": "source_review", "/quellenfreigaben/:reviewId": "source_review",
    },
    "inbox": {"/posteingang/:batchId": "batch"},
}
EXEMPT = {
    # Legacy classification receipts have their own IDs, distinct from admission reviews.
    "/altquellen/:reviewId": "P1",
    "/teilungserklaerung/import/:importId/review": "P1", "/klaerungsfaelle/:caseId": "P3",
    "/zuordnungen/:versionId": "P3", "/posteingang/belege/:documentRefId": "P3", "/mahnungen/:dunningId": "P2",
}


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
    paths = dict(FAMILIES[family])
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
    if family == "weg":
        weg = data["weg"]
        unit = f"/objekte/{weg['property']}/einheiten/{weg['u1']}"
        paths["/weg-abrechnungen"] = None
        paths[unit] = None
        required[unit] = 'td button:has-text("Eigentum beenden")'
        paths["/weg-abrechnungen/:draft"] = "correction"
    if family == "work":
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
            checks = names if public else names + " frame"
            if pattern in EXEMPT:
                message = await page.locator(".app-main").inner_text()
                if not re.search("nicht gefunden|nicht geladen|nicht verfügbar|nicht mehr zugänglich|not found|existiert nicht", message, re.I):
                    failures.append(f"{pattern}: missing not-found state")
            elif pattern == "/meldungen":
                # A loaded notification list has only plain links or an explicit empty state.
                await expect(page.locator(".app-main .meldung-row").first.or_(
                    page.get_by_text("Keine Meldungen vorhanden.", exact=True),
                )).to_be_visible()
            else:
                checks += " loaded"
            if pattern in required:
                await expect(page.locator(required[pattern]).first).to_be_visible()
            if family == "weg" and pattern == unit:
                await expect(page.get_by_role("button", name="Korrigieren", exact=True)).to_have_count(2)
            failures.extend(f"{pattern}: {item}" for item in await audit(page, checks))
        finally:
            if pattern in gates:
                await page.unroute(f"**/api/{endpoint}")
    assert not failures, "\n".join(failures)
