const $ = (selector, from = document) => from.querySelector(selector);
const number = new Intl.NumberFormat("en");
const plural = (n, word) => `${number.format(n)} ${word}${n === 1 ? "" : "s"}`;

const form = $("#ask");
const task = $("#task");
const limit = $("#limit");
const message = $("#message");
const copy = $("#copy");
const find = $(".actions button");
const buddy = $(".buddy");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
let asked = "";
let running;
let answer;
let showing = "codelamp";

function make(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

const place = ({ path, start, end }) => `${path}:${start}-${end}`;
const lines = ({ start, end }) => (start === end ? `line ${start}` : `lines ${start} to ${end}`);

function split(path) {
  const cut = path.lastIndexOf("/") + 1;
  return [path.slice(0, cut), path.slice(cut)];
}

function sentence(list) {
  const text = list.join(", ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/* The buddy on the question box shows what Codelamp is doing */

let resting;
function feel(mood, forMs) {
  clearTimeout(resting);
  buddy.dataset.mood = mood;
  if (forMs) resting = setTimeout(feel, forMs, "idle");
}

function look(x, y) {
  buddy.style.setProperty("--x", `${x}px`);
  buddy.style.setProperty("--y", `${y}px`);
}

addEventListener("pointermove", (event) => {
  if (calm.matches || event.pointerType === "touch") return;
  const box = buddy.getBoundingClientRect();
  const x = event.clientX - box.left - box.width / 2;
  const y = event.clientY - box.top - box.height / 2;
  const far = Math.max(1, Math.hypot(x, y));
  const reach = Math.min(1, far / 80);
  look((x / far) * 5 * reach, (y / far) * 4 * reach);
});

// While someone types, it reads along instead of watching the pointer.
task.addEventListener("input", () => {
  if (calm.matches) return;
  const line = task.value.slice(0, task.selectionStart).split("\n").at(-1).length;
  look(-5 + Math.min(1, line / 80) * 8, 4);
});

buddy.addEventListener("animationend", (event) => {
  if (event.animationName === "pop-up") buddy.classList.remove("new");
});
buddy.addEventListener("pointerdown", () => feel("found", 900));

/* Answers */

function card(piece, id, why) {
  const [dir, name] = split(piece.path);
  const pre = make("pre", { tabIndex: 0 });
  pre.setAttribute("aria-label", `Code from ${place(piece)}`);
  piece.lines.forEach((html, i) => {
    // The server escapes the code, so only its colouring tags are left.
    const line = make("code", { innerHTML: html || " " });
    line.dataset.line = piece.start + i;
    pre.append(line);
  });
  const node = make(
    "article",
    { id },
    make(
      "div",
      { className: "title" },
      make("h3", {}, make("b", {}, name), " ", make("small", {}, lines(piece))),
      make("span", { className: "size" }, plural(piece.tokens, "token")),
      make("span", { className: "dir" }, dir),
      make("p", { className: "why" }, why),
    ),
    pre,
  );
  return node;
}

function spend(side, data, max, note) {
  const box = $(`#${side}-spend`);
  const width = (tokens) => `${(100 * tokens) / max}%`;
  const parts = (data.picks ?? []).map((piece, i) => {
    const id = `${side}-${i}`;
    const label = `${place(piece)}, ${plural(piece.tokens, "token")}`;
    const part = make("a", { href: `#${id}`, title: label });
    part.setAttribute("aria-label", label);
    part.style.width = width(piece.tokens);
    const mark = (on) => () => {
      part.classList.toggle("on", on);
      document.getElementById(id)?.classList.toggle("on", on);
    };
    for (const event of ["pointerenter", "focus"]) part.addEventListener(event, mark(true));
    for (const event of ["pointerleave", "blur"]) part.addEventListener(event, mark(false));
    part.addEventListener("click", () => show(side));
    return part;
  });
  const shown = (data.picks ?? []).reduce((sum, piece) => sum + piece.tokens, 0);
  if (data.tokens > shown) {
    const part = make("span", { title: `Files named only, ${plural(data.tokens - shown, "token")}` });
    part.style.width = width(data.tokens - shown);
    parts.push(part);
  }
  $(".bar", box).replaceChildren(...parts);
  $("p", box).textContent = note;
}

function files(items, detail) {
  return make(
    "ul",
    { className: "files" },
    ...items.map((item) => {
      const [dir, name] = split(item.path);
      const row = make(
        "li",
        {},
        make("span", {}, make("b", {}, name), " ", make("span", { className: "dir" }, dir)),
        make("span", { className: "at" }, `${item.start}-${item.end}`),
      );
      const text = detail(item);
      if (text) row.append(make("small", {}, text));
      return row;
    }),
  );
}

function fold(key, title, ...children) {
  const node = make("details", {}, make("summary", {}, title), ...children);
  node.dataset.key = key;
  return node;
}

const FILES_SHOWN = 8;
const names = (item) => item.names.join("  ");
const WHY_LEFT_OUT = {
  room: "left out, no room under this limit",
  file: "left out, two from the same file are already shown",
};

function codelampCards({ picks, others, left_out }) {
  const body = picks.map((piece, i) => card(piece, `codelamp-${i}`, sentence(piece.reasons)));
  if (!picks.length && !others.length) {
    body.push(make("p", {}, "Nothing in this project matched the question."));
  }
  const panel = make("section", { className: "panel" });
  if (others.length) {
    panel.append(
      make("h3", {}, "Named without code"),
      make("p", { className: "about" }, "The next best files. Claude can open these lines itself."),
      files(others.slice(0, FILES_SHOWN), names),
    );
    const rest = others.slice(FILES_SHOWN);
    if (rest.length) panel.append(fold("named", plural(rest.length, "more file"), files(rest, names)));
  }
  for (const group of left_out) {
    const more = group.total - group.items.length;
    panel.append(
      fold(
        group.why,
        `${plural(group.total, "piece")} ${WHY_LEFT_OUT[group.why]}`,
        files(group.items, (item) => sentence(item.reasons)),
        ...(more ? [make("p", { className: "about" }, `And ${number.format(more)} more.`)] : []),
      ),
    );
  }
  if (panel.childElementCount) body.push(panel);
  return body;
}

function grepCards({ problem, picks, keywords }, known) {
  if (problem) return [make("p", { className: "about" }, problem)];
  const about = keywords.length
    ? `Searched for ${keywords.join(", ")}. Files with the rarest words come first, with the lines around each match.`
    : "The question has no words worth searching for.";
  return [
    make("p", { className: "about" }, about),
    ...picks.map((piece, i) =>
      card(piece, `grep-${i}`, known.has(piece.path) ? "Also in Codelamp’s answer" : "Not in Codelamp’s answer"),
    ),
  ];
}

function fill(side, nodes, fresh) {
  const box = $(`#${side}`);
  const open = new Set([...box.querySelectorAll("details[open]")].map((node) => node.dataset.key));
  box.classList.toggle("fresh", fresh);
  box.replaceChildren(...nodes);
  box.querySelectorAll("details").forEach((node) => (node.open = open.has(node.dataset.key)));
}

const paths = (items = []) => new Set(items.map((item) => item.path));

function show(side) {
  showing = side;
  $(".switch").dataset.show = side;
  for (const button of document.querySelectorAll(".switch button")) {
    button.setAttribute("aria-pressed", String(button.dataset.show === side));
  }
  $("#codelamp").hidden = side !== "codelamp";
  $("#grep").hidden = side !== "grep";
  copy.hidden = side !== "codelamp";
}

async function ask({ fresh = false } = {}) {
  running?.abort();
  const request = (running = new AbortController());
  const max = Number(limit.value);
  const slow = setTimeout(() => (find.textContent = "Searching"), 200);
  try {
    const response = await fetch("api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ task: asked, max_tokens: max }),
      signal: request.signal,
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    about(data);
    answer = data;
    const { codelamp, grep } = data;
    const known = paths([...codelamp.picks, ...codelamp.others]);
    const used = (side) => `${number.format(side.tokens)} tokens, `;
    spend("codelamp", codelamp, max, `${used(codelamp)}${plural(known.size, "file")}`);
    spend("grep", grep, max, grep.problem || `${used(grep)}${plural(paths(grep.picks).size, "file")}`);
    fill("codelamp", codelampCards(codelamp), fresh);
    fill("grep", grepCards(grep, known), fresh);
    message.textContent = "";
    if (fresh) feel(known.size ? "found" : "lost", 1400);
    $("#results").hidden = false;
    document.body.classList.add("asked");
    if (fresh) scrollTo({ top: 0, behavior: "instant" });
    show(fresh ? "codelamp" : showing);
    if (fresh && !calm.matches) {
      for (const bar of document.querySelectorAll(".bar")) {
        bar.animate([{ clipPath: "inset(0 100% 0 0)" }, { clipPath: "inset(0)" }], {
          duration: 450,
          easing: "cubic-bezier(0.77, 0, 0.175, 1)",
        });
      }
    }
  } catch (error) {
    if (error.name === "AbortError") return;
    feel("lost", 2400);
    message.textContent =
      error instanceof TypeError
        ? "Codelamp is not running. Start it again in the terminal, then retry."
        : error.message;
  } finally {
    clearTimeout(slow);
    if (running === request) {
      find.textContent = "Find code";
      if (buddy.dataset.mood === "searching") feel("idle");
    }
  }
}

function about({ project, files }) {
  document.title = `${project} - Codelamp`;
  $("#project").textContent = `${project}, ${plural(files, "file")}`;
}

function showLimit() {
  $("#limit-value").textContent = number.format(limit.value);
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  asked = task.value.trim();
  if (!asked) return;
  message.textContent = "";
  feel("searching");
  ask({ fresh: true });
});
task.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    form.requestSubmit();
  }
});
for (const example of document.querySelectorAll(".examples button")) {
  example.addEventListener("click", () => {
    task.value = example.textContent;
    form.requestSubmit();
  });
}
for (const button of document.querySelectorAll(".switch button")) {
  button.addEventListener("click", () => show(button.dataset.show));
}

let waiting;
limit.addEventListener("input", () => {
  showLimit();
  clearTimeout(waiting);
  waiting = setTimeout(ask, 40);
});

let relabel;
function label(text) {
  const span = $("span", copy);
  span.classList.add("changing");
  clearTimeout(relabel);
  relabel = setTimeout(() => {
    span.textContent = text;
    span.classList.remove("changing");
    if (text !== "Copy answer") relabel = setTimeout(label, 1600, "Copy answer");
  }, 120);
}
copy.addEventListener("click", () => {
  navigator.clipboard.writeText(answer.codelamp.text).then(
    () => {
      label("Copied");
      feel("wink", 900);
    },
    () => label("Could not copy"),
  );
});

// The benchmark bars grow once, when they first come into view.
const charts = $(".charts");
if (!calm.matches) {
  charts.classList.add("waiting");
  new IntersectionObserver(([entry], observer) => {
    if (!entry.isIntersecting) return;
    charts.classList.remove("waiting");
    observer.disconnect();
  }, { threshold: 0.35 }).observe(charts);
}

showLimit();
fetch("api/about").then((response) => response.json()).then(about, () => {});
