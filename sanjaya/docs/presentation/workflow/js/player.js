// Scene clock, transitions and controls.
(() => {
  const $ = (id) => document.getElementById(id);
  const scenes = window.SCENES, stage = $("stage"), view = $("view"), ticks = $("ticks");
  const playbackRate = 1.6;
  const pointer = window.POINTER = { x: -999, y: -999 };
  let index = 0, t = 0, step = 0, motion = 0, last = 0, paused = false, switching = 0;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  let intro = true, entering = false, reveal = 0, travel = 0;
  let introSpin = 0, opening = true;
  const bar = $("bar");

  scenes.forEach((s, i) => {
    const b = document.createElement("button");
    b.title = `${i + 1}. ${s.title}`; b.setAttribute("aria-label", `Scene ${i + 1}: ${s.title}`);
    b.innerHTML = "<span><b></b></span>"; b.onclick = () => go(i); ticks.append(b);
  });
  const fills = [...ticks.querySelectorAll("b")];

  function show(i, startWithSky = false) {
    opening = startWithSky;
    intro = i === 0;
    introSpin = 0;
    entering = false;
    reveal = travel = 0;
    index = i; t = step = motion = 0; const s = scenes[i];
    $("title").textContent = s.title; $("text").textContent = s.text;
    document.querySelectorAll("#legend li").forEach((li) => li.classList.toggle("on", s.kinds.includes(li.dataset.kind)));
    [...ticks.children].forEach((b, k) => (k === i ? b.setAttribute("aria-current", "step") : b.removeAttribute("aria-current")));
    history.replaceState(null, "", `#${i + 1}`);
  }
  function go(i) {
    if (switching || i < 0 || i >= scenes.length || i === index) return;
    // Scene 1 to 2 has no fade: the Earth stays on screen and scene 2 shrinks it from where it was.
    if (index === 0 && i === 1 && !intro) { window.HANDOFF = { t, spin: introSpin }; show(i); setPaused(false); return; }
    window.HANDOFF = null;
    view.classList.add("leaving");
    switching = setTimeout(() => { switching = 0; show(i); setPaused(false); view.classList.remove("leaving"); }, 330);
  }
  function setPaused(v) { paused = v; $("pause").textContent = v ? "Resume" : "Pause"; }
  function replay() { t = step = motion = 0; reveal = travel = 0; entering = false; setPaused(false); }
  function finish() { opening = intro = entering = false; t = scenes[index].length; step = (scenes[index].steps?.length || 1) - 1; setPaused(true); }
  function forward() {
    if (switching) return;
    if (opening) { opening = false; setPaused(false); return; }
    // A stepped scene moves to its next stage first.
    const steps = scenes[index].steps;
    if (!intro && steps && step < steps.length - 1) { t = steps[step]; step += 1; setPaused(false); return; }
    if (!intro) return go(index + 1);
    entering = true;
    setPaused(false);
  }
  function back() {
    if (index === 0 && !switching) { opening = intro && !entering; intro = true; replay(); }
    else if (step > 0 && !switching) { step -= 1; t = scenes[index].steps[step]; setPaused(false); }
    else go(index - 1);
  }
  function fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen(); else document.documentElement.requestFullscreen?.();
  }
  function render() {
    const s = scenes[index];
    const p = intro ? D.ease(travel) : 1;
    const content = D.on(p, .5, .5);
    const titleAlpha = intro ? D.ease(reveal) : 1;
    $("earth").style.opacity = D.lerp(1, .58, titleAlpha * (1 - p));
    bar.style.visibility = opening ? "hidden" : "visible";
    bar.style.setProperty("--intro-opacity", titleAlpha);
    document.querySelector("#bar .mark").style.opacity = content;
    D.frame(() => {
      const progress = Math.min(t, s.length);
      if (intro) {
        D.earth({ x: 800, y: D.lerp(450, 480, p), r: D.lerp(350, 212, p),
          az: .5, el: .36 }, introSpin);
      } else {
        s.draw(progress, reduced.matches ? progress : s.steps ? motion : t, introSpin);
      }
      if (index === 0) {
        const width = D.lerp(900, 220, p);
        D.fade(titleAlpha, () =>
          D.wordmark(D.lerp(800, 1420, p), D.lerp(450 - 11 * 900 / 119, 222, p), width));
      }
    }, 1 - p, introSpin / .035);
    let line = ""; for (const [at, words] of s.beats) if (content && t >= at) line = words;
    if ($("caption").textContent !== line) $("caption").textContent = line;
    const quiet = s.quiet ? 1 - s.quiet(t) : content;
    $("head").style.opacity = quiet; $("caption").style.opacity = quiet; $("legend").style.opacity = quiet;
    // Highlight Next while a stage is holding for the presenter.
    $("next").classList.toggle("waiting", !!s.steps && t >= s.steps[step]);
    fills.forEach((f, k) => { f.style.width = k < index ? "100%" : k > index ? "0" : `${Math.min(100, t / s.length * 100)}%`; });
  }
  function loop(now) {
    const dt = Math.min(0.1, Math.max(0, (now - last) / 1000)); last = now;
    if (!paused && !switching) {
      if (intro) {
        if (!reduced.matches) introSpin += dt * .035;
        if (!opening) reveal = reduced.matches ? 1 : Math.min(1, reveal + dt / 1.25);
        if (entering) {
          travel = reduced.matches ? 1 : Math.min(1, travel + dt / 1.45);
          if (travel === 1) intro = entering = false;
        }
      } else {
        const s = scenes[index];
        motion += dt * playbackRate;
        t = s.steps ? Math.min(s.steps[step], t + dt * playbackRate) : t + dt * playbackRate;
      }
    }
    render(); requestAnimationFrame(loop);
  }
  function fit() {
    const k = Math.min(innerWidth / 1600, innerHeight / 900);
    stage.style.transform = `translate(${(innerWidth - 1600 * k) / 2}px, ${(innerHeight - 900 * k) / 2}px) scale(${k})`;
    D.resize(Math.min(2, k * (devicePixelRatio || 1)));
  }

  $("prev").onclick = back; $("next").onclick = forward;
  view.addEventListener("click", () => { if (opening) forward(); });
  $("replay").onclick = replay; $("pause").onclick = () => setPaused(!paused); $("full").onclick = fullscreen;
  addEventListener("click", (e) => e.target.closest?.("button")?.blur());
  addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (e.repeat && ["ArrowRight", "ArrowLeft", "PageDown", "PageUp"].includes(k)) {
      e.preventDefault();
      return;
    }
    if (k === "ArrowRight" || k === "PageDown") forward();
    else if (k === "ArrowLeft" || k === "PageUp") back();
    else if (k === "ArrowDown") finish();
    else if (k === "Home") go(0);
    else if (k === "End") go(scenes.length - 1);
    else if (k === " " && e.target.tagName !== "BUTTON") setPaused(!paused);
    else if (k === "r" || k === "R") replay();
    else if (k === "f" || k === "F") fullscreen();
    else if (k === "h" || k === "H") document.body.classList.toggle("clean");
    else return;
    e.preventDefault();
  });
  addEventListener("pointermove", (e) => {
    const r = stage.getBoundingClientRect(); pointer.x = (e.clientX - r.left) / r.width * 1600; pointer.y = (e.clientY - r.top) / r.height * 900;
  });
  addEventListener("resize", fit);

  fit();
  const initial = D.clamp((parseInt(location.hash.slice(1), 10) || 1) - 1, 0, scenes.length - 1);
  show(initial, initial === 0);
  render();
  const fonts = ["400 18px Inter", "500 18px Inter", "400 18px Plex", "500 18px Plex"].map((f) => document.fonts.load(f));
  Promise.allSettled([D.loadEarth(), ...fonts]).then(() => { last = performance.now(); requestAnimationFrame(loop); });
})();
