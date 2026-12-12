// LegendX Hub — Booster-style site interactions

// ---- Store & Checkout Configuration ----
// Edit productId or priceLabel here anytime to bind Komerza instant checkout & pricing badges.
const KOMERZA_PLANS = {
  starter: {
    slots: 10,
    name: "Starter Plan Capacity",
    productId: "7f7594d8-58a6-4834-b828-2835f0509e62",
    priceLabel: "",     // Optional: e.g. "$14.99/mo"
    url: "https://legendx.mykomerza.com",
  },
  pro: {
    slots: 25,
    name: "Pro Plan Capacity",
    productId: "7bed46d5-6dd3-4f91-9ff9-9ca570318b65",
    priceLabel: "",
    url: "https://legendx.mykomerza.com",
  },
  ultra: {
    slots: 50,
    name: "Ultra Plan Capacity",
    productId: "ea6acd68-78ce-439d-a025-b1d3b1d6501e",
    priceLabel: "",
    url: "https://legendx.mykomerza.com",
  },
};

(() => {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const finePointer = matchMedia("(hover: hover) and (pointer: fine)").matches;

  // Bind Komerza Embed SDK (on-site checkout modal) to tier buttons
  let komerzaInited = false;
  const bindKomerza = () => {
    $$(".buy").forEach((el) => {
      const planKey = el.dataset.plan;
      const cfg = KOMERZA_PLANS[planKey];
      if (!cfg) return;
      if (cfg.priceLabel) {
        const pEl = $(`#price-${cfg.slots}`);
        if (pEl && !$(".price-tag", pEl)) {
          const tag = document.createElement("span");
          tag.className = "price-tag";
          tag.textContent = cfg.priceLabel;
          pEl.appendChild(tag);
        }
      }
      if (cfg.productId) {
        el.dataset.kmrzaProductId = cfg.productId;
        el.dataset.kmrzaQuantity = "1";
        el.dataset.kmrzaTheme = "light";
      }
    });
    if (!komerzaInited && typeof window.Komerza !== "undefined") {
      komerzaInited = true;
      window.Komerza.init();
    }
  };
  bindKomerza();
  const sdk = $("#komerza-sdk");
  if (sdk) sdk.addEventListener("load", bindKomerza);
  addEventListener("load", bindKomerza);
  let tries = 0;
  const pollKmrza = setInterval(() => {
    bindKomerza();
    if (komerzaInited || ++tries > 20) clearInterval(pollKmrza);
  }, 250);

  // ---- Smooth anchor scrolling ----
  const nav = $(".nav");
  let scrollRaf = null;
  const easeInOutCubic = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
  const smoothScrollTo = (targetY) => {
    cancelAnimationFrame(scrollRaf);
    const startY = scrollY;
    const dist = targetY - startY;
    const dur = Math.min(1100, Math.max(450, Math.abs(dist) * 0.45));
    const t0 = performance.now();
    const step = (now) => {
      const k = Math.min(1, (now - t0) / dur);
      scrollTo(0, startY + dist * easeInOutCubic(k));
      if (k < 1) scrollRaf = requestAnimationFrame(step);
    };
    scrollRaf = requestAnimationFrame(step);
  };
  ["wheel", "touchstart", "keydown"].forEach((ev) =>
    addEventListener(ev, () => cancelAnimationFrame(scrollRaf), { passive: true }));

  $$('a[href^="#"]').forEach((a) => a.addEventListener("click", (e) => {
    const id = a.getAttribute("href");
    if (!id || id.length < 2) return;
    const target = id === "#top" ? document.body : $(id);
    if (!target) return;
    e.preventDefault();
    const y = target === document.body ? 0 : target.getBoundingClientRect().top + scrollY - nav.offsetHeight + 1;
    smoothScrollTo(Math.max(0, y));
    history.replaceState(null, "", id);
  }));

  // ---- Reveal on scroll (reliable on hash jumps too) ----
  const reveals = $$(".reveal");
  const skipAnim = location.search.includes("showall=1");
  if (!skipAnim && "IntersectionObserver" in window) {
    document.documentElement.classList.add("has-reveal");
  }
  const revealVisible = () => {
    const vh = window.innerHeight || 900;
    reveals.forEach((el) => {
      if (el.classList.contains("in")) return;
      const rect = el.getBoundingClientRect();
      if (skipAnim || rect.top < vh * 1.15) {
        const siblings = $$(":scope > .reveal", el.parentElement);
        const i = Math.max(0, siblings.indexOf(el));
        el.style.setProperty("--d", `${Math.min(i, 5) * 60}ms`);
        el.classList.add("in");
      }
    });
  };
  if (!skipAnim && "IntersectionObserver" in window) {
    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        const siblings = $$(":scope > .reveal", e.target.parentElement);
        const i = Math.max(0, siblings.indexOf(e.target));
        e.target.style.setProperty("--d", `${Math.min(i, 5) * 60}ms`);
        e.target.classList.add("in");
        io.unobserve(e.target);
      });
    }, { threshold: 0.05, rootMargin: "0px 0px -10px 0px" });
    reveals.forEach((el) => io.observe(el));
    addEventListener("scroll", revealVisible, { passive: true });
    addEventListener("hashchange", () => setTimeout(revealVisible, 60));
    requestAnimationFrame(revealVisible);
    setTimeout(revealVisible, 250);
  } else {
    reveals.forEach((el) => el.classList.add("in"));
  }

  // ---- Nav scroll state & active tab ----
  const onScroll = () => nav.classList.toggle("scrolled", scrollY > 8);
  addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  const navLinks = $$(".nav-tabs a");
  if ("IntersectionObserver" in window) {
    const so = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        navLinks.forEach((a) => a.classList.toggle("active", a.getAttribute("href") === `#${e.target.id}`));
      });
    }, { rootMargin: "-42% 0px -52% 0px" });
    navLinks.forEach((a) => { const s = $(a.getAttribute("href")); if (s) so.observe(s); });
  }

  // ---- Hero 3D tilt ----
  const tilt = $("#tilt");
  const hero = $(".hero");
  if (tilt && hero && finePointer) {
    const REST = { rx: 3, ry: -7 };
    const MAX = 11;
    const cur = { rx: REST.rx, ry: REST.ry, mx: 50, my: 30 };
    const goal = { ...cur };
    let raf = null;

    const loop = () => {
      let moving = false;
      for (const k of ["rx", "ry", "mx", "my"]) {
        cur[k] += (goal[k] - cur[k]) * 0.1;
        if (Math.abs(goal[k] - cur[k]) > 0.01) moving = true;
      }
      tilt.style.setProperty("--rx", `${cur.rx.toFixed(2)}deg`);
      tilt.style.setProperty("--ry", `${cur.ry.toFixed(2)}deg`);
      tilt.style.setProperty("--mx", `${cur.mx.toFixed(1)}%`);
      tilt.style.setProperty("--my", `${cur.my.toFixed(1)}%`);
      raf = moving ? requestAnimationFrame(loop) : null;
    };
    const kick = () => { if (!raf) raf = requestAnimationFrame(loop); };

    hero.addEventListener("pointermove", (e) => {
      const r = tilt.getBoundingClientRect();
      const x = Math.max(-1, Math.min(1, (e.clientX - (r.left + r.width / 2)) / (r.width / 2)));
      const y = Math.max(-1, Math.min(1, (e.clientY - (r.top + r.height / 2)) / (r.height / 2)));
      goal.ry = x * MAX;
      goal.rx = -y * MAX * 0.8;
      goal.mx = 50 + x * 50;
      goal.my = 50 + y * 50;
      tilt.style.setProperty("--go", "1");
      kick();
    });
    hero.addEventListener("pointerleave", () => {
      goal.rx = REST.rx; goal.ry = REST.ry;
      tilt.style.setProperty("--go", "0");
      kick();
    });
  }

  // ---- Showcase carousel + lightbox ----
  const captions = [
    "Minimal Ceramic White Game Hub across Windows, macOS, iOS & Android.",
    "Desktop Home Cockpit, Live Telemetry & Bot Activity Feed.",
    "Local Saved Accounts, In-App Creation, ECD Import & Bandai Namco ID.",
    "Story, Events, Boss Rush, Auto Missions & Live Stage Progress.",
    "Cloud Multi-Farm with Shared 10 / 25 / 50 Subscription Quota.",
    "Mission Auto-Claim & Event Stage Automation.",
    "Visual Character Box, Auto Team Builder & Auto Training.",
    "Summon Portals with Mandatory Spend-Confirmation Prompts.",
    "Preferences, Pacing Guard, Language & Auto-Update Controls.",
    "Native iOS Smartphone Home Cockpit & In-App Account Creation.",
    "Android Cloud Multi-Runner & Dokkan Utilities with Downloads Sync.",
  ];
  const slides = $$(".slide");
  const caption = $("#caption");
  const count = $("#count");
  const pad = (n) => String(n).padStart(2, "0");
  let current = 0, timer = null, busy = false;

  const go = (dir) => {
    if (busy || !slides.length) return;
    busy = true;
    const prev = slides[current];
    current = (current + dir + slides.length) % slides.length;
    const next = slides[current];

    next.style.transition = "none";
    next.style.transform = `translateX(${dir * 12}%) scale(1.04)`;
    next.style.clipPath = dir > 0 ? "inset(0 0 0 35%)" : "inset(0 35% 0 0)";
    next.offsetWidth;
    next.style.transition = "";
    next.classList.add("is-on");
    next.style.transform = "";
    next.style.clipPath = "inset(0 0 0 0)";

    prev.classList.remove("is-on");
    prev.style.transform = `translateX(${-dir * 8}%) scale(.96)`;

    caption.style.opacity = 0;
    setTimeout(() => {
      caption.textContent = captions[current];
      count.textContent = `${pad(current + 1)} / ${pad(slides.length)}`;
      caption.style.opacity = 1;
    }, 180);

    setTimeout(() => {
      prev.style.transition = "none";
      prev.style.transform = "";
      prev.style.clipPath = "";
      prev.offsetWidth;
      prev.style.transition = "";
      busy = false;
    }, 780);
  };
  caption.style.transition = "opacity .22s";

  const stop = () => { clearInterval(timer); timer = null; };
  const start = () => { if (!timer) timer = setInterval(() => go(1), 5200); };
  let touched = false;
  const userNav = (dir) => { touched = true; stop(); go(dir); };

  $(".arrow.prev").addEventListener("click", () => userNav(-1));
  $(".arrow.next").addEventListener("click", () => userNav(1));

  const slidesBox = $(".slides");
  let sx = null, sy = null, swiped = false;
  slidesBox.addEventListener("touchstart", (e) => { sx = e.touches[0].clientX; sy = e.touches[0].clientY; swiped = false; }, { passive: true });
  slidesBox.addEventListener("touchend", (e) => {
    if (sx === null) return;
    const dx = e.changedTouches[0].clientX - sx, dy = e.changedTouches[0].clientY - sy;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) { swiped = true; userNav(dx < 0 ? 1 : -1); }
    sx = null;
  });

  const stage = $(".stage");
  const lb = $("#lightbox");
  const lbImg = $("img", lb);
  let stageVisible = false;
  addEventListener("keydown", (e) => {
    if (!stageVisible || lb.open) return;
    if (e.key === "ArrowRight") userNav(1);
    if (e.key === "ArrowLeft") userNav(-1);
  });

  if ("IntersectionObserver" in window && stage) {
    new IntersectionObserver(([e]) => {
      stageVisible = e.isIntersecting;
      e.isIntersecting && !touched ? start() : stop();
    }, { threshold: 0.35 }).observe(stage);
  }

  slidesBox.addEventListener("click", () => {
    if (swiped) { swiped = false; return; }
    const img = $("img", slides[current]);
    lbImg.src = img.currentSrc || img.src;
    lbImg.alt = img.alt;
    stop();
    lb.showModal();
  });
  $(".lb-close").addEventListener("click", () => lb.close());
  lb.addEventListener("click", (e) => { if (e.target === lb) lb.close(); });

  // ---- Shared Pool Live Simulator ----
  const tierNames = { 10: "Starter Plan Capacity", 25: "Pro Plan Capacity", 50: "Ultra Plan Capacity" };
  let activeTier = 50;
  const rDbl = $("#r-dbl"), oDbl = $("#o-dbl");
  const barDbl = $("#bar-dbl"), barDok = $("#bar-dok");
  const lblDbl = $("#lbl-dbl"), lblDok = $("#lbl-dok");
  const totalEl = $("#calc-total"), noteEl = $("#calc-note"), nameEl = $("#calc-tier-name");

  const updateSimulator = () => {
    const dbl = Math.max(0, Math.min(activeTier, +rDbl.value));
    const dok = activeTier - dbl;
    const pct = Math.round((dbl / activeTier) * 100);
    oDbl.textContent = `${dbl} slots`;
    rDbl.style.setProperty("--p", `${pct}%`);
    barDbl.style.width = `${pct}%`;
    barDok.style.width = `${100 - pct}%`;
    lblDbl.textContent = dbl;
    lblDok.textContent = dok;
    nameEl.textContent = tierNames[activeTier];
    totalEl.textContent = `${dbl} DBL + ${dok} Dokkan`;
    noteEl.innerHTML = `Using <b>${activeTier} / ${activeTier}</b> shared slots simultaneously across both games.`;
  };

  $$(".tpill").forEach((btn) => btn.addEventListener("click", () => {
    activeTier = +btn.dataset.tier;
    $$(".tpill").forEach((b) => b.classList.toggle("is-on", b === btn));
    rDbl.max = String(activeTier);
    rDbl.value = String(Math.floor(activeTier / 2));
    updateSimulator();
  }));
  rDbl.addEventListener("input", updateSimulator);
  updateSimulator();
})();
