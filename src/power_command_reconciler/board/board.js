"use strict";
(() => {
  const { labels: words, severities, sites } = JSON.parse(document.getElementById("data").textContent);
  const REPLAY_STEP_MS = 900;
  const openCommands = new Set();
  let site; // the site on screen
  let timer = null; // set while the replay is playing

  // ---------- helpers ----------

  const label = name => words[name] ?? name;
  const byId = id => document.getElementById(id);
  const ms = timestamp => Date.parse(timestamp);
  const hhmm = timestamp => timestamp.slice(11, 16);
  const hhmmss = timestamp => timestamp.slice(11, 19);
  const number = value => value.toLocaleString("en-US");
  const kw = value => `${number(value)} kW`;

  function ago(seconds) {
    const whole = Math.floor(seconds);
    const minutes = Math.floor(whole / 60);
    const rest = whole % 60;
    if (!minutes) return `${rest} s ago`;
    return rest ? `${minutes} min ${rest} s ago` : `${minutes} min ago`;
  }

  // Text from records is only ever set as text, never as HTML.
  function element(tag, properties = {}, ...children) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
  }

  function shape(tag, attributes, text = "") {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
    node.textContent = text;
    return node;
  }

  const muted = text => element("span", { className: "muted", textContent: text });

  function dot(severity, meaning = label(severity)) {
    const node = element("span", { className: "dot", title: meaning, role: "img", ariaLabel: meaning });
    node.style.background = `var(--${severity})`;
    return node;
  }

  // ---------- one state of one site ----------

  const lastState = () => site.states.length - 1;
  const position = () => Number(byId("slider").value);

  function show(index) {
    const state = site.states[index];
    byId("slider").value = index;
    byId("slider").setAttribute("aria-valuetext", hhmmss(state.as_of));
    byId("clock").textContent = hhmmss(state.as_of);
    byId("as-of").textContent = `${hhmmss(state.as_of)} UTC`;
    byId("tooltip").hidden = true;
    showSiteSeverity(site, state.severity);
    showPower(state.current_power);
    showChart(state);
    showControllers(state.controllers);
    if (index === lastState()) pause();
  }

  function showSiteSeverity(which, severity) {
    byId("sites").children[sites.indexOf(which)].firstElementChild.replaceWith(dot(severity));
  }

  function showPower(current) {
    const item = (label, value, ...rest) =>
      element("div", {}, muted(label), element("strong", { textContent: value }), ...rest);
    const items = [];
    if (site.baseline_power_kw !== null) items.push(item("Base power", kw(site.baseline_power_kw)));
    if (!current) {
      items.push(item("Current power", "No data"));
    } else {
      const mark = [];
      if (current.stale) mark.push(dot("warning", label("stale")));
      else if (current.measurement.over_limit) mark.push(dot("critical", label("over_limit")));
      items.push(item("Current power", kw(current.measurement.power_kw), ...mark, muted(ago(current.age_seconds))));
    }
    byId("power").replaceChildren(...items);
  }

  function showControllers(controllers) {
    byId("controllers").replaceChildren(...controllers.map(controller =>
      element("section", { className: "card" },
        element("div", { className: "controller-name" },
          element("h2", { textContent: controller.controller_id }),
          muted(controller.connection ? label(controller.connection) : "")),
        ...effectiveCommands(controller).reverse().map(commandRow))));
  }

  // In the order they start. A command replaced before it started was never effective.
  function effectiveCommands(controller) {
    return controller.commands.filter(c => ms(c.effective_from) < ms(c.effective_until));
  }

  function commandRow(command) {
    const [record] = command.records;
    const asked = `${hhmmss(record.effective_at)} to ${hhmmss(record.expires_at)}`;
    const row = element("details", { className: "command", open: openCommands.has(record.idempotency_key) },
      element("summary", {},
        dot(command.severity),
        element("strong", { textContent: kw(record.target_max_power_kw) }),
        muted(`${hhmm(command.effective_from)} to ${hhmm(command.effective_until)}`),
        element("span", { textContent: label(command.state) }),
        element("span", { className: "muted arrow", textContent: "\u203A" })),
      element("ul", { className: "history" }, ...command.history.map(entry =>
        element("li", {},
          element("time", { textContent: hhmmss(entry.at) }),
          element("span", { textContent: label(entry.event) }),
          muted(entry.record_id === record.id ? asked : "")))));
    row.addEventListener("toggle", () => {
      if (row.open) openCommands.add(record.idempotency_key);
      else openCommands.delete(record.idempotency_key);
    });
    return row;
  }

  // ---------- the power chart ----------

  const HEIGHT = 190;
  const MARGIN = { left: 24, right: 24, top: 38, bottom: 44 };
  const AXIS_Y = HEIGHT - 22;
  const LABEL_EVERY_MEASUREMENT_UP_TO = 12;

  function measurementColor(measurement) {
    if (measurement.limit_kw === null) return "var(--inactive)";
    return measurement.over_limit ? "var(--critical)" : "var(--ok)";
  }

  // Every measurement of the site, against the limits that were effective at the time.
  function showChart(state) {
    const width = Math.max(300, byId("chart").clientWidth);
    const { measurements } = state;
    const chart = shape("svg", {
      width, height: HEIGHT, role: "img",
      "aria-label": `Power: ${measurements.map(r => `${kw(r.power_kw)} at ${hhmmss(r.observed_at)}`).join(", ") || "no measurements"}`,
    });
    const scale = chartScale(width);
    const labelled = []; // boxes already taken by text
    drawTimeAxis(chart, scale, state);
    drawLimits(chart, scale, state, labelled);
    drawMeasurements(chart, scale, measurements, labelled);
    byId("chart").replaceChildren(chart);
  }

  // The scale fits the last state, so it does not change during a replay.
  function chartScale(width) {
    const last = site.states[lastState()];
    const start = Math.min(ms(site.states[0].as_of), ...last.measurements.map(r => ms(r.observed_at)));
    const end = Math.max(ms(last.as_of), start + 1);
    const values = [
      ...last.measurements.map(r => r.power_kw),
      ...last.controllers.flatMap(effectiveCommands).map(c => c.records[0].target_max_power_kw),
    ];
    const high = Math.max(...values, 1);
    const low = Math.min(...values, high - 1);
    const right = width - MARGIN.right;
    return {
      start, end, right,
      x: time => MARGIN.left + (Math.min(Math.max(time, start), end) - start) / (end - start) * (right - MARGIN.left),
      y: value => MARGIN.top + (high - value) / (high - low) * (HEIGHT - MARGIN.top - MARGIN.bottom),
    };
  }

  function drawTimeAxis(chart, { start, end, right, x }, state) {
    chart.append(shape("line", { x1: MARGIN.left, x2: right, y1: AXIS_Y, y2: AXIS_Y, stroke: "var(--line)" }));
    const fiveMinutes = 5 * 60 * 1000;
    const widthPerLabel = 110;
    const step = fiveMinutes * Math.ceil((end - start) / fiveMinutes / (right / widthPerLabel));
    for (let time = Math.ceil(start / step) * step; time <= end; time += step) {
      chart.append(
        shape("line", { x1: x(time), x2: x(time), y1: AXIS_Y, y2: AXIS_Y + 4, stroke: "var(--muted)" }),
        shape("text", { x: x(time), y: HEIGHT - 5, "text-anchor": "middle" }, hhmm(new Date(time).toISOString())));
    }
    const now = ms(state.as_of);
    if (now < end) {
      chart.append(shape("line", { x1: x(now), x2: x(now), y1: 4, y2: AXIS_Y, stroke: "var(--line)", "stroke-width": 2 }));
    }
  }

  function drawLimits(chart, { right, x, y }, state, labelled) {
    const dashed = { stroke: "var(--text)", "stroke-width": 1.5, "stroke-dasharray": "5 4" };
    const now = ms(state.as_of);
    const limits = state.controllers.flatMap(effectiveCommands)
      .map(c => ({ from: ms(c.effective_from), to: Math.min(ms(c.effective_until), now), limit: c.records[0].target_max_power_kw }))
      .filter(l => l.from <= l.to);
    // Two controllers can have the same limit at the same time: draw it once.
    const distinct = [...new Map(limits.map(l => [JSON.stringify(l), l])).values()];
    for (const { from, to, limit } of distinct) {
      chart.append(shape("line", { x1: x(from), x2: x(to), y1: y(limit), y2: y(limit), ...dashed }));
      for (const next of distinct.filter(l => l.from === to && l.limit !== limit)) {
        chart.append(shape("line", { x1: x(to), x2: x(to), y1: y(limit), y2: y(next.limit), ...dashed }));
      }
      const left = Math.min(x(from), right - 90);
      const box = { left, right: left + 90, top: y(limit) + 4, bottom: y(limit) + 19 };
      if (labelled.some(other => overlap(box, other))) continue; // the command below has the number
      labelled.push(box);
      chart.append(shape("text", { x: left, y: y(limit) + 16 }, `Limit ${number(limit)}`));
    }
  }

  function drawMeasurements(chart, { right, x, y }, measurements, labelled) {
    if (!measurements.length) return;
    const timeX = measurement => x(ms(measurement.observed_at));
    const powerY = measurement => y(measurement.power_kw);

    let marked = measurements;
    if (measurements.length > LABEL_EVERY_MEASUREMENT_UP_TO) {
      const highest = measurements.reduce((a, b) => (b.power_kw > a.power_kw ? b : a));
      marked = [...new Set([highest, measurements.at(-1), measurements[0]])];
      measurements.slice(1).forEach((measurement, i) => chart.append(shape("line", {
        x1: timeX(measurements[i]), y1: powerY(measurements[i]), x2: timeX(measurement), y2: powerY(measurement),
        stroke: measurementColor(measurement), "stroke-width": 2,
      })));
    }

    for (const measurement of marked) {
      const cy = powerY(measurement);
      chart.append(shape("circle", {
        cx: timeX(measurement), cy, r: 5, fill: measurementColor(measurement), stroke: "var(--surface)", "stroke-width": 2,
      }));
      // The label goes above the dot, or below it. With no room for either, the tooltip has it.
      const middle = Math.min(Math.max(timeX(measurement), MARGIN.left + 26), right - 26);
      const box = offset => ({ left: middle - 27, right: middle + 27, top: cy + offset - 11, bottom: cy + offset + 17 });
      const fits = offset => box(offset).bottom < AXIS_Y && !labelled.some(other => overlap(box(offset), other));
      const offset = [-23, 18].find(fits);
      if (offset === undefined) continue;
      labelled.push(box(offset));
      chart.append(
        shape("text", { x: middle, y: cy + offset, "text-anchor": "middle", class: "value" }, number(measurement.power_kw)),
        shape("text", { x: middle, y: cy + offset + 13, "text-anchor": "middle" }, hhmmss(measurement.observed_at)));
    }

    chart.addEventListener("pointermove", event => {
      const pointer = event.clientX - chart.getBoundingClientRect().left;
      const distance = measurement => Math.abs(timeX(measurement) - pointer);
      const nearest = measurements.reduce((a, b) => (distance(b) < distance(a) ? b : a));
      const tooltip = byId("tooltip");
      tooltip.textContent = `${hhmmss(nearest.observed_at)}  ${kw(nearest.power_kw)}`;
      tooltip.style.left = `${Math.min(event.clientX + 12, innerWidth - 180)}px`;
      tooltip.style.top = `${event.clientY + 14}px`;
      tooltip.hidden = false;
    });
    chart.addEventListener("pointerleave", () => { byId("tooltip").hidden = true; });
  }

  function overlap(a, b) {
    return a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top;
  }

  // ---------- replay ----------

  function pause() {
    clearInterval(timer);
    timer = null;
    byId("play").textContent = position() === lastState() ? "Replay" : "Play";
  }

  function play() {
    if (position() === lastState()) show(0);
    clearInterval(timer);
    timer = setInterval(() => show(Math.min(position() + 1, lastState())), REPLAY_STEP_MS);
    byId("play").textContent = "Pause";
  }

  function setReplay(on) {
    pause();
    byId("replay").hidden = !on;
    byId("enter").hidden = on;
    byId("as-of").hidden = on;
  }

  byId("enter").onclick = () => { setReplay(true); show(0); play(); };
  byId("exit").onclick = () => { setReplay(false); show(lastState()); };
  byId("play").onclick = () => (timer ? pause() : play());
  byId("slider").oninput = () => { pause(); show(position()); };

  // ---------- sites ----------

  function openSite(next) {
    if (site) showSiteSeverity(site, site.states[lastState()].severity);
    site = next;
    byId("name").textContent = site.name;
    byId("slider").max = lastState();
    sites.forEach((s, i) => byId("sites").children[i].setAttribute("aria-pressed", s === site));
    setReplay(false);
    show(lastState());
  }

  byId("sites").replaceChildren(...sites.map(s => {
    const button = element("button", {}, dot(s.states.at(-1).severity), s.name);
    button.onclick = () => openSite(s);
    return button;
  }));
  byId("legend").replaceChildren(...severities.map(severity =>
    element("div", {}, dot(severity), label(severity))));
  addEventListener("resize", () => showChart(site.states[position()]));
  openSite(sites[0]);
})();
