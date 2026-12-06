/* Captain Broadcast V5 composition, adapted from the supplied S6 studio.
   Match values arrive in inert JSON. This file is the only executable script. */
(() => {
  const data = JSON.parse(document.getElementById("broadcast-data").textContent);
  const target = document.getElementById("broadcast");
  const white = "#F5F3ED";
  const dash = "—";
  const entities = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
  const esc = value => String(value ?? dash).replace(/[&<>"']/g, char => entities[char]);
  const upper = value => String(value ?? dash).toUpperCase();
  const metrics = document.createElement("canvas").getContext("2d");
  const text = (x, y, value, size, fill = white, weight = 800, anchor = "start", style = "") =>
    `<text x="${x}" y="${y}" fill="${fill}" font-size="${size}" font-weight="${weight}" text-anchor="${anchor}" ${style}>${esc(value)}</text>`;

  function fitText(x, y, value, width, size, fill, weight = 800, anchor = "start", style = "") {
    const label = String(value ?? dash);
    const measure = (str, fontSize) => {
      metrics.font = `${style.includes("italic") ? "italic " : ""}${weight} ${fontSize}px Arial`;
      return metrics.measureText(str).width + str.length * (style.includes("letter-spacing") ? 1 : 0);
    };
    let fitted = size;
    while (fitted > 13 && measure(label, fitted) > width) fitted--;
    if (measure(label, fitted) <= width) return text(x, y, label, fitted, fill, weight, anchor, style);
    const abbreviated = Array.from(label);
    while (abbreviated.length && measure(abbreviated.join("") + "…", fitted) > width) abbreviated.pop();
    return `<g><title>${esc(label)}</title>${text(x, y, abbreviated.join("") + "…", fitted, fill, weight, anchor, style)}</g>`;
  }

  function image(uri, x, y, w, h, fit, opacity = 1) {
    // All images are server-resolved raster data URIs.
    if (!/^data:image\/(png|webp);base64,[A-Za-z0-9+/=]+$/.test(uri || "")) return "";
    return `<image href="${uri}" x="${x}" y="${y}" width="${w}" height="${h}" preserveAspectRatio="${fit}" opacity="${opacity}"/>`;
  }

  function palette(team, mode) {
    return mode === "home"
      ? {base: team.primary, back: team.secondary, ink: team.ink}
      : {base: team.secondary, back: team.primary, ink: team.altInk};
  }

  function badge(x, y, width, label, fill) {
    return `<rect x="${x}" y="${y + 10}" width="${width}" height="20" rx="2" fill="${fill}"/>`
      + text(x + width / 2, y + 24, label, 12, "#121A17", 900, "middle");
  }

  function performerRow(row, x, y, odd, bowling, colour) {
    const [name, figures, extra] = row || [dash, dash, dash];
    const flags = row?.[bowling ? 3 : 2] || {};
    const ink = flags.potm ? "#F5CC65" : flags.impact ? "#68F59A" : white;
    const background = flags.potm ? "#48351F" : flags.impact ? "#12372B" : odd ? "#1B1634" : "#231E3D";
    const accent = flags.potm ? "#EAC15B" : flags.impact ? "#58E68A" : colour;
    let left = x + 340;
    let labels = "";
    if (flags.potm) {
      left -= 62;
      labels += badge(left, y, 58, "POTM", "#EAC15B");
    }
    if (flags.impact) {
      left -= 76;
      labels += badge(left, y, 72, "IMPACT", "#59E991");
    }
    const value = Number.parseInt(figures, 10);
    const milestone = bowling ? (value >= 5 ? "5W" : "") : (value >= 100 ? "100" : value >= 50 ? "50" : "");
    if (milestone) {
      labels += text(left - 7, y + 24, milestone, 12, "#DDCDA7", 800, "end");
      left -= 29;
    }
    return `<rect x="${x + 1}" y="${y}" width="518" height="39" fill="${background}"/>
      <rect x="${x + 1}" y="${y}" width="3" height="39" fill="${accent}"/>`
      + fitText(x + 13, y + 27, upper(name), left - x - 24, 23, ink)
      + labels
      + fitText(x + 507, y + 28, bowling && figures !== dash ? `${figures}  ·  ${extra}` : figures,
        160, 25, ink, 900, "end");
  }

  function innings(team, mode, score, y, id) {
    const x = 32, w = 1040, h = 57, top = y + 59;
    const {base, back, ink} = palette(team, mode);
    const header = team[mode];
    let card = `<defs><clipPath id="bar${id}"><rect x="${x}" y="${y}" width="${w}" height="${h}"/></clipPath></defs>
      <g clip-path="url(#bar${id})"><rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${base}"/>`;
    if (header) {
      card += team.custom[mode]
        ? image(header, x, y, w, h, "xMidYMid slice", .35)
        : image(header, x, y - 35, w, h + 70, "none", .8);
      card += `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${base}" opacity=".60"/>`;
    }
    card += `<path d="M${x} ${y}H${x + 77}L${x + 65} ${y + h}H${x}Z" fill="${back}"/>`
      + (image(team.logo, x + 8, y + 4, 51, 49, "xMidYMid meet")
         || fitText(x + 35, y + 36, upper(team.code), 58, 20, mode === "home" ? team.altInk : team.ink, 900, "middle"))
      + fitText(x + 90, y + 36, upper(team.name), 610, 28, ink, 900, "start", 'letter-spacing=".3"')
      + fitText(x + w - 178, y + 35, `${data.oversLabel} ${score.overs}`, 155, 19, ink, 700, "end")
      + fitText(x + w - 13, y + 40, `${score.runs}-${score.wickets}`, 157, 42, ink, 900, "end",
        'font-style="italic" letter-spacing="-1.6"')
      + `</g><rect x="${x}" y="${y + h}" width="${w}" height="2" fill="${back}"/>
        <rect x="${x}" y="${top}" width="${w}" height="185" fill="#14102D" fill-opacity=".97"/>
        <rect x="${x}" y="${top}" width="${w}" height="25" fill="#30264D"/>
        <path d="M${x + 520} ${top}V${top + 185}" stroke="#627087" stroke-opacity=".7"/>`
      + text(x + 13, top + 18, "BATTING", 14, "#B8C5D8", 800, "start", 'letter-spacing="1.3"')
      + text(x + 507, top + 18, "RUNS / BALLS", 14, "#B8C5D8", 800, "end")
      + text(x + 533, top + 18, "OPPOSITION BOWLING", 14, "#B8C5D8", 800, "start", 'letter-spacing="1.3"')
      + text(x + w - 13, top + 18, "W-R / OVERS", 14, "#B8C5D8", 800, "end");
    for (let i = 0; i < 4; i++) {
      const rowY = top + 25 + i * 40;
      card += performerRow(score.batting[i], x, rowY, i % 2, false, base)
        + performerRow(score.bowling[i], x + 520, rowY, i % 2, true, base);
    }
    return card;
  }

  function portrait(team, mode, id, x, w) {
    const y = 135, h = 500, cx = x + w / 2;
    const {base, back} = palette(team, mode);
    const c = team.captain;
    let panel = `<defs><clipPath id="cap${id}"><rect x="${x}" y="${y}" width="${w}" height="${h}"/></clipPath>
        <linearGradient id="shade${id}" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#101528" stop-opacity=".10"/>
          <stop offset=".65" stop-color="#101528" stop-opacity="0"/><stop offset="1" stop-color="#101528" stop-opacity=".84"/>
        </linearGradient></defs>
      <g clip-path="url(#cap${id})"><rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${base}"/>`
      + image(team[mode], x, y, w, h, "xMidYMid slice", .75)
      + `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="#0B1020" opacity=".20"/>`;
    if (c.photo && c.width && c.height) {
      // Preserve the V5 fill and alpha-centred anchor. Keep the top of the
      // subject inside the panel and keep the inferred face away from its edges.
      const scale = Math.max((h - 24) / c.height, w * 1.05 / c.width) * c.zoom / 100;
      const anchor = (c.anchor ?? c.width / 2) * scale;
      const pan = Math.max(-w * .26, Math.min(w * .26, c.pan));
      const lift = Math.max(-16, c.lift);
      panel += image(c.photo, cx - anchor + pan, y + 24 + lift, c.width * scale, c.height * scale, "xMidYMid meet");
    } else {
      panel += image(team.logo, x + 24, y + 150, w - 48, 150, "xMidYMid meet", .85)
        || `<g opacity=".67" fill="#13192A" stroke="${back}" stroke-opacity=".35" stroke-width="2">
          <ellipse cx="${cx}" cy="${y + 133}" rx="45" ry="58"/>
          <path d="M${cx - 22} ${y + 177}L${cx - 23} ${y + 195}Q${cx - 76} ${y + 208} ${cx - 87} ${y + 253}
            L${cx - 99} ${y + 440}H${cx + 99}L${cx + 87} ${y + 253}Q${cx + 76} ${y + 208} ${cx + 23} ${y + 195}L${cx + 22} ${y + 177}Z"/></g>`;
    }
    return panel + `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="url(#shade${id})"/>
      <rect x="${x}" y="${y}" width="${w}" height="4" fill="${back}"/>`
      + fitText(cx, y + 26, upper(team.code), w - 14, 18, "#FFFFFF", 900, "middle", 'letter-spacing="2"')
      + fitText(cx, y + h - 32, upper(c.name || "Captain"), w - 14, 18, "#FFFFFF", 900, "middle")
      + text(cx, y + h - 13, c.name ? "TEAM CAPTAIN" : "PORTRAIT UNAVAILABLE",
        11, "#FFFFFF", 700, "middle", 'letter-spacing="1.5"') + "</g>";
  }

  function render() {
    const [a, b] = data.sides;
    const stage = upper(data.stage || "");
    const final = ["FINAL", "THE FINAL", "CHAMPIONSHIP"].includes(stage);
    const accent = data.isS6 ? (final ? "#D4AF37" : "#A3EF36") : "#C2D3E5";
    // The result band carries the winning side's own colour so it reads as part of
    // that team's identity, matching its innings header above. The brand accent is
    // kept for finals (championship gold) and for matches with no decisive winner.
    const winnerIndex = data.winner
      ? [a, b].findIndex(side => upper(side.name) === upper(data.winner))
      : -1;
    const band = winnerIndex >= 0 && !final
      ? palette([a, b][winnerIndex], data.modes[winnerIndex])
      : {base: accent, ink: "#14102D"};
    const header = [data.match == null ? "" : `MATCH ${data.match}`, stage].filter(Boolean).join("   /   ");
    const tournament = upper(data.tournament || "Match summary");
    const aCode = upper(a.code), bCode = upper(b.code);
    const fixture = [data.isS6 ? "#CMUS6" : null, `#${aCode}v${bCode}`, data.venue?.toUpperCase()].filter(Boolean).join("  /  ");
    const margin = upper(data.margin).replace(/^BY /, "WON BY ");
    let svg = `<svg xmlns="http://www.w3.org/2000/svg" width="1536" height="864" viewBox="0 0 1536 864" font-family="Arial, Helvetica, sans-serif" role="img">
      <title>${esc(data.tournament)} — Match Summary</title><defs>
      <linearGradient id="top" x1="0" x2="1"><stop stop-color="#14102D"/><stop offset="1" stop-color="#26194D"/></linearGradient>
      <linearGradient id="award"><stop stop-color="#392D1B"/><stop offset="1" stop-color="#171A2A"/></linearGradient>
      <clipPath id="brandhead"><rect width="1536" height="107"/></clipPath></defs>
      <rect width="1536" height="864" fill="#14102D"/>`
      + image(data.art.cover, 0, 0, 1536, 864, "xMidYMid slice", .55)
      + image(data.art.stadium, 0, 0, 1536, 864, "xMidYMid slice", .23)
      + `<rect width="1536" height="864" fill="#14102D" opacity=".48"/>
        <path d="M0 0H1536V107H0Z" fill="url(#top)"/><g clip-path="url(#brandhead)">`
      + image(data.art.pattern, 790, -12, 750, 138, "xMidYMid slice", .92)
      + `<path d="M1110 0H1536V107H1048Z" fill="#14102D" fill-opacity=".96"/></g>
        <rect x="0" y="104" width="1536" height="3" fill="${accent}"/>
        <rect x="0" y="0" width="8" height="864" fill="${data.isS6 ? "#6F45F5" : "#697891"}"/>`
      + fitText(32, 27, header, 750, 19, "#D6C9FF", 800, "start", 'letter-spacing="1.3"')
      + text(30, 81, "MATCH SUMMARY", 56, white, 900, "start", 'font-style="italic" letter-spacing="-1.8"');
    if (data.preview) svg += text(1015, 28, "SAMPLE PREVIEW", 13, white, 800, "end");
    if (data.isS6) {
      const suffix = tournament.endsWith(" LEAGUE");
      svg += image(final ? data.art.finalMark : data.art.mark, 1120, 10, 84, 84, "xMidYMid meet")
        + fitText(1216, suffix ? 35 : 52, suffix ? tournament.slice(0, -7) : tournament, 292, 24, white, 900,
          "start", 'font-style="italic"')
        + (suffix ? text(1216, 60, "LEAGUE", 24, white, 900, "start", 'font-style="italic"') : "")
        + `<path d="M1216 69H1390L1381 94H1207Z" fill="${accent}"/>`
        + text(1298, 87, "SEASON 6", 16, "#14102D", 900, "middle", 'letter-spacing="2"');
    } else {
      svg += fitText(1490, 52, tournament, 420, 23, white, 900, "end")
        + text(1490, 82, `SEASON ${data.season}`, 22, accent, 900, "end");
    }
    svg += innings(a, data.modes[0], data.innings[0], 119, "A") + innings(b, data.modes[1], data.innings[1], 379, "B")
      + `<rect x="1087" y="119" width="417" height="530" fill="#0B1122" stroke="#5A5679"/>
        <rect x="1090" y="119" width="411" height="15" fill="#222A40"/>`
      + portrait(a, data.modes[0], "A", 1090, 205) + portrait(b, data.modes[1], "B", 1297, 204)
      + `<path d="M1296 135V635" stroke="#FFFFFF" stroke-opacity=".32"/>
        <rect x="1090" y="635" width="411" height="14" fill="#242C43"/>
        <rect x="32" y="638" width="1040" height="63" fill="${band.base}"/>
        <rect x="32" y="638" width="1040" height="2" fill="#FFFFFF" opacity=".6"/>
        <path d="M990 638H1010L972 701H952Z" fill="#14102D" opacity=".14"/>`
      + fitText(47, 659, upper(data.winner || "Match result"), 1000, 17, band.ink)
      + fitText(45, 688, margin, 1005, 31, band.ink, 900, "start", 'font-style="italic"')
      + `<rect x="32" y="713" width="1472" height="87" fill="url(#award)" stroke="#9B7940"/>
        <rect x="32" y="713" width="5" height="87" fill="#EAC15B"/>
        <g transform="translate(53 734)" fill="#EAC15B"><path d="M0 0H39V17Q39 34 19.5 34Q0 34 0 17Z M16 32H23V47H16Z M7 45H32V51H7Z"/>
        <path d="M0 4H-8V15Q-8 24 3 24M39 4H47V15Q47 24 36 24" stroke="#EAC15B" fill="none" stroke-width="3"/></g>`
      + text(132, 739, "PLAYER OF THE MATCH", 16, "#EAC15B", 800, "start", 'letter-spacing="1.8"')
      + fitText(130, 778, upper(data.potm), 570, 34, "#FFFFFF", 900)
      + fitText(1487, 775, data.potmFigures, 650, 26, "#F5CC65", 800, "end")
      + image(data.art.pattern, 32, 812, 1472, 38, "xMidYMid slice")
      + `<rect x="32" y="812" width="1472" height="38" fill="#14102D" opacity=".74"/>`;
    if (data.isS6) {
      svg += text(48, 837, "THE PURSUIT OF GREATNESS", 15, white, 800, "start", 'letter-spacing="1.1"')
        + text(768, 837, "CLAIM THE CROWN.", 18, accent, 900, "middle", 'letter-spacing="1.2"');
    }
    svg += fitText(1487, 837, fixture, 520, 15, white, 800, "end") + "</svg>";
    target.innerHTML = svg;
  }

  function renderTeam() {
    const team = data.sides[0], mode = data.modes[0];
    target.innerHTML = `<svg xmlns="http://www.w3.org/2000/svg" width="1064" height="586" viewBox="0 0 1064 586"
      font-family="Arial, Helvetica, sans-serif" role="img"><title>${esc(team.name)} branding preview</title>
      <rect width="1064" height="586" fill="#14102D"/>
      <defs><clipPath id="team-header"><rect width="1064" height="70"/></clipPath></defs>
      <g clip-path="url(#team-header)" transform="translate(-20 8)">${innings(team, mode, data.innings[0], 0, "A")}</g>
      <g transform="translate(0 -61)">${portrait(team, mode, "A", 429, 205)}</g></svg>`;
  }

  const draw = data.teamPreview ? renderTeam : render;
  draw();
  if (data.preview) {
    window.addEventListener("message", event => {
      if (event.source !== window.parent || event.data?.type !== "captain-broadcast-pose") return;
      const {side, field, value} = event.data;
      const limits = {zoom: [70, 150], pan: [-60, 60], lift: [-100, 100]};
      if (![0, 1].includes(side) || !Object.hasOwn(limits, field) || !Number.isFinite(value)) return;
      const [min, max] = limits[field];
      data.sides[side].captain[field] = Math.max(min, Math.min(max, value));
      draw();
    });
  }
})();
