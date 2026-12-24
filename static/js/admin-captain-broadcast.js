(() => {
  const postPose = (frame, side, field, value) => {
    frame.contentWindow?.postMessage({type: "captain-broadcast-pose", side, field, value: Number(value)}, "*");
  };

  function showValue(input) {
    const output = input.form?.querySelector(`[data-value-for="${input.name}"]`)
      || input.closest("label")?.querySelector("output");
    if (output) output.value = input.value;
  }

  const teamEditor = document.getElementById("captain-broadcast");
  if (teamEditor) {
    const headers = document.getElementById("broadcast-headers");
    const portraits = document.getElementById("broadcast-portraits");
    const settings = JSON.parse(document.getElementById("broadcast-portrait-settings").textContent);
    const preview = document.getElementById("broadcast-live-preview");
    const status = document.getElementById("broadcast-preview-status");
    const frame = preview.querySelector("iframe");
    const teamForm = document.querySelector('input[value="save_team"]')?.form;
    const player = portraits?.elements.portrait_player_id;
    const sliders = [...(portraits?.querySelectorAll('input[type="range"]') || [])];
    let request;

    function selectPlayer() {
      const current = settings[player.value] || {};
      portraits.elements.portrait.value = "";
      for (const slider of sliders) {
        slider.value = current[slider.name] ?? (slider.name === "zoom" ? 100 : 0);
        showValue(slider);
      }
    }

    async function updateTeam() {
      if (!preview.open) return;
      request?.abort();
      const controller = new AbortController();
      request = controller;
      const fields = new FormData();
      const mode = preview.querySelector("select").value;
      const preset = headers.elements.artwork_preset;
      fields.set("csrf_token", headers.elements.csrf_token.value);
      fields.set("header", mode);
      fields.set("preset", preset.value);
      if (preset.value !== (preset.querySelector("[selected]")?.value || "")) fields.set("use_preset", "1");
      if (headers.elements[`remove_${mode}`]?.checked) fields.set("remove_header", "1");
      const headerFile = headers.elements[mode].files[0];
      if (headerFile) fields.set("header_file", headerFile);
      if (player) {
        fields.set("player_id", player.value || "0");
        const photo = portraits.elements.portrait.files[0];
        if (photo) fields.set("portrait", photo);
      }
      for (const slider of sliders) fields.set(slider.name, slider.value);
      for (const colour of ["primary", "secondary"]) {
        const input = teamForm?.elements[`${colour}_color`];
        if (input) fields.set(colour, input.value);
      }
      status.textContent = "";
      try {
        const result = await fetch(teamEditor.dataset.previewUrl, {
          method: "POST", body: fields, signal: controller.signal,
        });
        if (result.ok) frame.srcdoc = await result.text();
        else if (result.status === 400 && result.headers.get("content-type")?.startsWith("text/plain"))
          status.textContent = await result.text();
        else status.textContent = "The branding preview could not load.";
      } catch (error) {
        if (error.name !== "AbortError") status.textContent = "The branding preview could not load.";
      }
    }

    if (player) {
      selectPlayer();
      player.addEventListener("change", () => { selectPlayer(); updateTeam(); });
      portraits.elements.portrait.addEventListener("change", updateTeam);
    }
    preview.addEventListener("toggle", updateTeam);
    preview.querySelector("select").addEventListener("change", updateTeam);
    headers.addEventListener("change", updateTeam);
    teamForm?.addEventListener("change", updateTeam);
    frame.addEventListener("load", () => {
      for (const slider of sliders) postPose(frame, 0, slider.name, slider.value);
    });
    for (const slider of sliders) slider.addEventListener("input", () => {
      showValue(slider);
      postPose(frame, 0, slider.name, slider.value);
    });
  }

  const design = document.getElementById("special-graphics");
  if (!design) return;
  const frame = document.getElementById("tournament-summary-preview");
  const html = document.getElementById("tournament-summary-html");
  const png = document.getElementById("tournament-summary-png");
  const controls = document.getElementById("broadcast-preview-controls");
  const season = document.getElementById("summary-season-number");
  const status = document.getElementById("broadcast-match-preview-status");
  const query = controls ? JSON.parse(document.getElementById("broadcast-preview-teams").textContent) : [];
  const inputs = controls ? [...controls.querySelectorAll("input,select")] : [];
  const sliders = inputs.filter(input => input.dataset.pose);
  const elements = [[frame, "src"], [html, "href"], [png, "href"]];

  function updateMatch({reload = true} = {}) {
    const variant = ["2", "3", "4"].includes(design.value) ? design.value : "1";
    if (controls) controls.hidden = variant !== "3";
    const teams = controls?.querySelectorAll('select[name^="team"]');
    const invalid = variant === "3" && teams?.[0].value && teams[0].value === teams[1].value;
    if (status) status.textContent = invalid ? "Choose two different franchises." : "";
    if (invalid) {
      html.hidden = png.hidden = true;
      return;
    }
    html.hidden = png.hidden = false;
    frame.style.aspectRatio = ["2", "4"].includes(variant) ? "3/2" : "16/9";
    for (const [element, attr] of elements) {
      if (element === frame && !reload) continue;
      const url = new URL(element.getAttribute(attr), location.href);
      url.search = "";
      url.searchParams.set("variant", variant);
      if (variant === "3") {
        if (season?.value && season.validity.valid) url.searchParams.set("season", season.value);
        for (const input of inputs) {
          if (input.value && (!input.dataset.pose || input.dataset.adjusted === "1"))
            url.searchParams.set(input.name, input.value);
        }
      }
      const next = url.pathname + url.search;
      if (next !== element.getAttribute(attr)) element.setAttribute(attr, next);
    }
  }

  function updateCaptain(team) {
    const side = team.name.at(-1);
    const select = controls.querySelector(`[name="captain${side}"]`);
    select.replaceChildren(new Option("Designated captain", ""), new Option("No portrait", "0"));
    for (const player of query.find(entry => String(entry.id) === team.value)?.players || []) {
      select.add(new Option(player.name, player.id));
    }
  }

  function resetPose(side) {
    const teamId = controls.querySelector(`[name="team${side}"]`).value;
    const team = query.find(entry => String(entry.id) === teamId);
    const captain = controls.querySelector(`[name="captain${side}"]`).value || team?.captain;
    const pose = team?.players.find(entry => String(entry.id) === String(captain));
    for (const slider of sliders.filter(input => input.name.endsWith(side))) {
      slider.dataset.adjusted = "0";
      slider.value = pose?.[slider.dataset.pose] ?? (slider.dataset.pose === "zoom" ? 100 : 0);
      showValue(slider);
    }
  }

  for (const team of inputs.filter(input => input.name.startsWith("team"))) {
    updateCaptain(team);
    resetPose(team.name.at(-1));
  }
  design.addEventListener("change", () => updateMatch());
  season?.addEventListener("change", () => updateMatch());
  for (const input of inputs) {
    if (input.dataset.pose) {
      input.addEventListener("input", () => {
        input.dataset.adjusted = "1";
        showValue(input);
        postPose(frame, Number(input.dataset.side), input.dataset.pose, input.value);
        updateMatch({reload: false});
      });
      continue;
    }
    input.addEventListener("change", () => {
      if (input.name.startsWith("team")) updateCaptain(input);
      if (/^(team|captain)/.test(input.name)) resetPose(input.name.at(-1));
      updateMatch();
    });
  }
  frame.addEventListener("load", () => {
    if (design.value !== "3") return;
    for (const slider of sliders) {
      if (slider.dataset.adjusted === "1") postPose(frame, Number(slider.dataset.side), slider.dataset.pose, slider.value);
    }
  });
})();
