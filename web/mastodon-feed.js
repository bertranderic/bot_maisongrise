/**
 * Widget léger sans dépendance pour afficher le fil d'un bot Mastodon
 * (posts boostés de programmation de jeux amateurs) sur n'importe quel site web.
 *
 * Utilisation HTML :
 *   <div
 *     data-mastodon-feed
 *     data-instance="https://mastodon.social"
 *     data-username="ton_bot_gamedev"
 *     data-limit="6"
 *   ></div>
 */
(function (global) {
  "use strict";

  const ALLOWED_TAGS = new Set([
    "P",
    "BR",
    "A",
    "SPAN",
    "STRONG",
    "EM",
    "B",
    "I",
    "CODE",
    "PRE",
    "UL",
    "OL",
    "LI",
    "BLOCKQUOTE",
  ]);

  function normalizeInstance(raw) {
    const trimmed = String(raw || "").trim().replace(/\/+$/, "");
    if (!trimmed) return "";
    return /^https?:\/\//i.test(trimmed) ? trimmed : "https://" + trimmed;
  }

  function isSafeUrl(url) {
    try {
      const parsed = new URL(url);
      return parsed.protocol === "https:" || parsed.protocol === "http:";
    } catch {
      return false;
    }
  }

  /**
   * Nettoie le HTML renvoyé par l'API Mastodon afin d'éviter toute faille XSS.
   */
  function sanitizeMastodonHtml(rawHtml) {
    const parser = new DOMParser();
    const doc = parser.parseFromString(rawHtml || "", "text/html");
    const fragment = document.createDocumentFragment();

    function walk(node, targetParent) {
      if (node.nodeType === Node.TEXT_NODE) {
        targetParent.appendChild(document.createTextNode(node.textContent || ""));
        return;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) return;

      const tag = node.tagName.toUpperCase();
      if (!ALLOWED_TAGS.has(tag)) {
        Array.from(node.childNodes).forEach((child) => walk(child, targetParent));
        return;
      }

      const el = document.createElement(tag.toLowerCase());
      if (tag === "A") {
        const href = node.getAttribute("href") || "";
        if (isSafeUrl(href)) {
          el.setAttribute("href", href);
          el.setAttribute("target", "_blank");
          el.setAttribute("rel", "noopener noreferrer nofollow");
        }
        const cls = node.getAttribute("class") || "";
        if (cls.includes("hashtag")) el.className = "mgf-hashtag";
        if (cls.includes("mention")) el.className = "mgf-mention";
      } else if (tag === "SPAN") {
        const cls = node.getAttribute("class") || "";
        if (cls.includes("invisible")) el.className = "mgf-invisible";
        if (cls.includes("ellipsis")) el.className = "mgf-ellipsis";
      }

      Array.from(node.childNodes).forEach((child) => walk(child, el));
      targetParent.appendChild(el);
    }

    Array.from(doc.body.childNodes).forEach((child) => walk(child, fragment));
    return fragment;
  }

  function formatRelativeDate(isoDate) {
    const date = new Date(isoDate);
    if (Number.isNaN(date.getTime())) return "";
    const diffSeconds = Math.floor((Date.now() - date.getTime()) / 1000);
    if (diffSeconds < 60) return "à l'instant";
    const diffMinutes = Math.floor(diffSeconds / 60);
    if (diffMinutes < 60) return "il y a " + diffMinutes + " min";
    const diffHours = Math.floor(diffMinutes / 60);
    if (diffHours < 24) return "il y a " + diffHours + " h";
    const diffDays = Math.floor(diffHours / 24);
    if (diffDays < 7) return "il y a " + diffDays + " j";
    return date.toLocaleDateString("fr-FR", {
      day: "numeric",
      month: "short",
      year: "numeric",
    });
  }

  function createEl(tag, className, textContent) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (textContent !== undefined) el.textContent = textContent;
    return el;
  }

  function renderHeader(account, instanceUrl) {
    const header = createEl("header", "mgf-header");

    const identity = createEl("div", "mgf-identity");
    if (account.avatar && isSafeUrl(account.avatar)) {
      const avatar = createEl("img", "mgf-bot-avatar");
      avatar.src = account.avatar;
      avatar.alt = account.display_name || account.username;
      avatar.loading = "lazy";
      identity.appendChild(avatar);
    }

    const meta = createEl("div", "mgf-bot-meta");
    const title = createEl(
      "h3",
      "mgf-bot-name",
      account.display_name || "@" + account.username
    );
    const host = new URL(instanceUrl).host;
    const handle = createEl(
      "p",
      "mgf-bot-handle",
      "@" + account.username + "@" + host
    );
    meta.appendChild(title);
    meta.appendChild(handle);
    identity.appendChild(meta);
    header.appendChild(identity);

    if (account.url && isSafeUrl(account.url)) {
      const followLink = createEl("a", "mgf-follow-btn", "Suivre sur Mastodon");
      followLink.href = account.url;
      followLink.target = "_blank";
      followLink.rel = "me noopener noreferrer";
      header.appendChild(followLink);
    }

    return header;
  }

  function renderMedia(attachments, sensitive) {
    if (!Array.isArray(attachments) || attachments.length === 0) return null;

    const wrapper = createEl("div", "mgf-media-wrap");
    if (sensitive) wrapper.classList.add("mgf-media-hidden");

    const grid = createEl(
      "div",
      "mgf-media-grid mgf-media-count-" + Math.min(attachments.length, 4)
    );

    attachments.slice(0, 4).forEach((item) => {
      const preview = item.preview_url || item.url;
      const fullUrl = item.url || preview;
      if (!isSafeUrl(fullUrl)) return;

      if (item.type === "video" || item.type === "gifv") {
        const video = createEl("video", "mgf-media-item");
        video.src = fullUrl;
        if (preview && isSafeUrl(preview)) video.poster = preview;
        video.controls = true;
        video.muted = true;
        video.playsInline = true;
        if (item.type === "gifv") video.loop = true;
        grid.appendChild(video);
      } else {
        const link = createEl("a", "mgf-media-link");
        link.href = fullUrl;
        link.target = "_blank";
        link.rel = "noopener noreferrer";

        const img = createEl("img", "mgf-media-item");
        img.src = isSafeUrl(preview) ? preview : fullUrl;
        img.alt = item.description || "Aperçu du projet de jeu";
        img.loading = "lazy";

        link.appendChild(img);
        grid.appendChild(link);
      }
    });

    wrapper.appendChild(grid);

    if (sensitive) {
      const btn = createEl(
        "button",
        "mgf-reveal-btn",
        "Média sensible — Cliquer pour afficher"
      );
      btn.type = "button";
      btn.addEventListener("click", function () {
        wrapper.classList.remove("mgf-media-hidden");
        btn.remove();
      });
      wrapper.appendChild(btn);
    }

    return wrapper;
  }

  function renderCard(status, botUsername) {
    const isBoost = Boolean(status.reblog);
    const post = isBoost ? status.reblog : status;
    const author = post.account || {};

    const card = createEl("article", "mgf-card");

    if (isBoost) {
      const boostBadge = createEl(
        "div",
        "mgf-boost-badge",
        "↻ Boosté par @" + botUsername
      );
      card.appendChild(boostBadge);
    }

    // Auteur du post original
    const authorRow = createEl("div", "mgf-author");
    if (author.avatar && isSafeUrl(author.avatar)) {
      const avatar = createEl("img", "mgf-avatar");
      avatar.src = author.avatar;
      avatar.alt = author.display_name || author.username || "";
      avatar.loading = "lazy";
      authorRow.appendChild(avatar);
    }

    const authorInfo = createEl("div", "mgf-author-info");
    const nameEl = createEl(
      "a",
      "mgf-author-name",
      author.display_name || author.username || "Créateur"
    );
    if (author.url && isSafeUrl(author.url)) {
      nameEl.href = author.url;
      nameEl.target = "_blank";
      nameEl.rel = "noopener noreferrer";
    }
    const acctEl = createEl("span", "mgf-author-acct", "@" + (author.acct || ""));
    authorInfo.appendChild(nameEl);
    authorInfo.appendChild(acctEl);
    authorRow.appendChild(authorInfo);

    const timeEl = createEl("time", "mgf-date", formatRelativeDate(post.created_at));
    timeEl.dateTime = post.created_at || "";
    authorRow.appendChild(timeEl);
    card.appendChild(authorRow);

    // Contenu (avec gestion des Content Warnings Mastodon)
    const bodyWrap = createEl("div", "mgf-content-wrap");
    const contentDiv = createEl("div", "mgf-content");
    contentDiv.appendChild(sanitizeMastodonHtml(post.content));

    if (post.spoiler_text) {
      const cwBox = createEl("div", "mgf-cw");
      const cwLabel = createEl("span", "mgf-cw-text", "CW : " + post.spoiler_text);
      const cwBtn = createEl("button", "mgf-cw-btn", "Afficher");
      cwBtn.type = "button";
      contentDiv.hidden = true;
      cwBtn.addEventListener("click", function () {
        contentDiv.hidden = !contentDiv.hidden;
        cwBtn.textContent = contentDiv.hidden ? "Afficher" : "Masquer";
      });
      cwBox.appendChild(cwLabel);
      cwBox.appendChild(cwBtn);
      bodyWrap.appendChild(cwBox);
    }

    bodyWrap.appendChild(contentDiv);
    card.appendChild(bodyWrap);

    // Médias
    const mediaEl = renderMedia(post.media_attachments, Boolean(post.sensitive));
    if (mediaEl) card.appendChild(mediaEl);

    // Pied de carte : stats + lien original
    const footer = createEl("footer", "mgf-card-footer");
    const stats = createEl(
      "span",
      "mgf-stats",
      "↻ " + (post.reblogs_count || 0) + "   ★ " + (post.favourites_count || 0)
    );
    footer.appendChild(stats);

    if (post.url && isSafeUrl(post.url)) {
      const openLink = createEl("a", "mgf-open-link", "Voir sur Mastodon ↗");
      openLink.href = post.url;
      openLink.target = "_blank";
      openLink.rel = "noopener noreferrer";
      footer.appendChild(openLink);
    }

    card.appendChild(footer);
    return card;
  }

  async function mount(container, overrides) {
    if (!container) return;
    const opts = overrides || {};
    const instance = normalizeInstance(opts.instance || container.dataset.instance);
    const username = String(opts.username || container.dataset.username || "")
      .trim()
      .replace(/^@/, "");
    const limit = Math.min(
      Math.max(parseInt(opts.limit || container.dataset.limit || "6", 10) || 6, 1),
      20
    );
    const onlyBoosts =
      String(opts.onlyBoosts ?? container.dataset.onlyBoosts ?? "false").toLowerCase() ===
      "true";
    const theme = opts.theme || container.dataset.theme || "auto";

    container.classList.add("mgf-root");
    container.dataset.mgfTheme = theme;
    container.innerHTML = "";

    if (!instance || !username) {
      container.appendChild(
        createEl(
          "p",
          "mgf-state mgf-error",
          "Configurez data-instance et data-username sur le conteneur du widget Mastodon."
        )
      );
      return;
    }

    container.appendChild(
      createEl("p", "mgf-state mgf-loading", "Chargement des projets de jeux amateurs...")
    );

    try {
      const lookupUrl =
        instance +
        "/api/v1/accounts/lookup?acct=" +
        encodeURIComponent(username);
      const accountResp = await fetch(lookupUrl, {
        headers: { Accept: "application/json" },
      });
      if (!accountResp.ok) {
        throw new Error("Compte introuvable (HTTP " + accountResp.status + ")");
      }
      const account = await accountResp.json();

      // On demande un peu plus de posts si on filtre uniquement les boosts
      const fetchLimit = onlyBoosts ? Math.min(limit * 2, 40) : limit;
      const statusesUrl =
        instance +
        "/api/v1/accounts/" +
        encodeURIComponent(account.id) +
        "/statuses?limit=" +
        fetchLimit +
        "&exclude_replies=true";
      const statusesResp = await fetch(statusesUrl, {
        headers: { Accept: "application/json" },
      });
      if (!statusesResp.ok) {
        throw new Error("Impossible de charger le fil (HTTP " + statusesResp.status + ")");
      }
      let statuses = await statusesResp.json();
      if (onlyBoosts) {
        statuses = statuses.filter((s) => Boolean(s.reblog));
      }
      statuses = statuses.slice(0, limit);

      container.innerHTML = "";
      container.appendChild(renderHeader(account, instance));

      if (statuses.length === 0) {
        container.appendChild(
          createEl(
            "p",
            "mgf-state",
            "Aucun post boosté pour le moment. Revenez bientôt !"
          )
        );
        return;
      }

      const grid = createEl("div", "mgf-grid");
      statuses.forEach((status) => {
        grid.appendChild(renderCard(status, account.username));
      });
      container.appendChild(grid);
    } catch (err) {
      container.innerHTML = "";
      container.appendChild(
        createEl(
          "p",
          "mgf-state mgf-error",
          "Impossible d'afficher le fil Mastodon : " + (err && err.message ? err.message : err)
        )
      );
    }
  }

  function mountAll() {
    document.querySelectorAll("[data-mastodon-feed]").forEach((el) => mount(el));
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", mountAll);
  } else {
    mountAll();
  }

  global.MastodonGameDevFeed = { mount, mountAll };
})(window);
