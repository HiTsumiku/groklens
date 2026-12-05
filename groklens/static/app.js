(function () {
  "use strict";

  const I18N = {
    en: {
      brand_tag: "X Intelligence",
      nav_home: "Analyze",
      nav_history: "History",
      nav_about: "About Grok",
      footer_desc: "GrokLens — Open-source X thread reconstruction & intelligence powered by Grok.",
      hero_title: "Turn any X post or thread into a structured intelligence brief.",
      hero_sub: "Reconstructs the focal post, parent chain, quoted post, and author self-thread without requiring an X API key — then distills claims, sentiment, entities, and follow-up questions.",
      tab_url: "X Post URL / ID",
      tab_text: "Paste Text Fallback",
      label_url: "X / Twitter Status URL or Numeric ID",
      btn_analyze: "Analyze Thread",
      hint_url: "Supports x.com, twitter.com, or raw tweet IDs. Threads are cached in SQLite.",
      btn_sample: "Try sample text",
      label_text: "Paste X post or thread text (separate thread posts with blank lines)",
      btn_analyze_text: "Analyze Pasted Text",
      opt_force_offline: "Force Offline Demo Mode (extractive + EN/ZH lexicon)",
      recent_heading: "Recent Intelligence Reports",
      view_all: "View all →",
      empty_recent: "No reports yet. Paste an X URL or text above to generate the first intelligence report.",
      about_heading: "About Grok Integration & Architecture",
      back_home: "← New Analysis",
      pasted_report_title: "Pasted Post Analysis",
      btn_copy_md: "Copy Markdown",
      sec_tldr: "TL;DR",
      sec_key_points: "Key Points",
      sec_claims: "Notable Claims & Stance",
      sec_why: "Why It Matters",
      sec_questions: "Suggested Follow-Up Questions",
      sec_thread: "Reconstructed Conversation",
      thread_parents: "Parent Chain",
      thread_focal: "Focal Post",
      thread_quoted: "Quoted Post",
      thread_self: "Author Self-Thread",
      sec_sentiment: "Sentiment",
      sec_entities: "Entities",
      ent_people: "People",
      ent_orgs: "Organizations",
      ent_topics: "Topics",
      sec_stats: "Thread Stats",
      stat_posts: "Posts",
      stat_words: "Words",
      stat_likes: "Likes",
      stat_reposts: "Reposts",
      stat_replies: "Replies",
      stat_views: "Views",
      ent_links: "Links",
      empty_history: "No intelligence reports stored yet.",
      prev_page: "← Previous",
      next_page: "Next →",
      status_analyzing: "Fetching & analyzing conversation...",
      status_copied: "Copied Markdown!",
      fallback_prompt: "X retrieval failed. Switched to Paste Text mode so you can still analyze it."
    },
    zh: {
      brand_tag: "X 帖子情报分析",
      nav_home: "开始分析",
      nav_history: "历史报告",
      nav_about: "关于 Grok",
      footer_desc: "GrokLens — 基于 Grok 的开源 X 串文重构与情报分析工具。",
      hero_title: "将任意 X 帖子或长串文转化为结构化情报简报。",
      hero_sub: "无需 X 账号或 API 密钥，自动重构主贴、父级上下文、引用贴与作者自回复串文，提炼核心观点、立场、情绪倾向、实体与延伸问题。",
      tab_url: "X 链接 / 帖子 ID",
      tab_text: "粘贴文本模式",
      label_url: "X / Twitter 帖子链接或数字 ID",
      btn_analyze: "分析串文",
      hint_url: "支持 x.com、twitter.com 链接或纯数字 ID，抓取结果自动缓存于 SQLite。",
      btn_sample: "填入示例文本",
      label_text: "粘贴 X 帖子或串文正文（多条串文请用空行分隔）",
      btn_analyze_text: "分析粘贴文本",
      opt_force_offline: "强制使用离线演示模式（抽取式摘要 + 中英文情绪词典）",
      recent_heading: "最近生成的报告",
      view_all: "查看全部 →",
      empty_recent: "暂无报告。请在上方输入 X 链接或粘贴文本以生成第一份情报报告。",
      about_heading: "关于 Grok 集成与架构",
      back_home: "← 新建分析",
      pasted_report_title: "粘贴文本分析报告",
      btn_copy_md: "复制 Markdown",
      sec_tldr: "核心摘要 (TL;DR)",
      sec_key_points: "要点提炼",
      sec_claims: "主要论断与立场",
      sec_why: "为什么重要",
      sec_questions: "建议追问",
      sec_thread: "重构对话上下文",
      thread_parents: "父级上下文",
      thread_focal: "目标主贴",
      thread_quoted: "引用原贴",
      thread_self: "作者后续串文",
      sec_sentiment: "情绪倾向",
      sec_entities: "关键实体",
      ent_people: "人物 / 账号",
      ent_orgs: "机构 / 项目",
      ent_topics: "主题 / 标签",
      sec_stats: "串文统计",
      stat_posts: "帖子数",
      stat_words: "词数",
      stat_likes: "点赞",
      stat_reposts: "转发",
      stat_replies: "回复",
      stat_views: "浏览",
      ent_links: "外链",
      empty_history: "暂未保存任何情报报告。",
      prev_page: "← 上一页",
      next_page: "下一页 →",
      status_analyzing: "正在抓取并分析对话...",
      status_copied: "已复制 Markdown！",
      fallback_prompt: "无法从 X 抓取该帖子，已为你切换至粘贴文本模式。"
    }
  };

  let currentLang = localStorage.getItem("groklens_lang") || "en";
  if (!I18N[currentLang]) currentLang = "en";

  function applyLanguage(lang) {
    currentLang = lang;
    localStorage.setItem("groklens_lang", lang);
    document.documentElement.lang = lang === "zh" ? "zh-CN" : "en";
    const dict = I18N[lang];
    document.querySelectorAll("[data-i18n]").forEach(function (el) {
      const key = el.getAttribute("data-i18n");
      if (dict[key]) {
        el.textContent = dict[key];
      }
    });
    const toggleBtn = document.getElementById("lang-toggle");
    if (toggleBtn) {
      toggleBtn.textContent = lang === "en" ? "中文 / EN" : "EN / 中文";
    }
  }

  const toggleBtn = document.getElementById("lang-toggle");
  if (toggleBtn) {
    toggleBtn.addEventListener("click", function () {
      applyLanguage(currentLang === "en" ? "zh" : "en");
    });
  }
  applyLanguage(currentLang);

  // Tabs on home page
  let activeTab = "url";
  const tabBtns = document.querySelectorAll(".tab-btn");
  function switchTab(tabName) {
    activeTab = tabName;
    tabBtns.forEach(function (b) {
      b.classList.toggle("active", b.getAttribute("data-tab") === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach(function (p) {
      p.classList.toggle("active", p.id === "panel-" + tabName);
    });
  }
  tabBtns.forEach(function (btn) {
    btn.addEventListener("click", function () {
      switchTab(btn.getAttribute("data-tab"));
    });
  });

  // Sample text helper
  const sampleBtn = document.getElementById("try-sample-btn");
  if (sampleBtn) {
    sampleBtn.addEventListener("click", function () {
      switchTab("text");
      const textInput = document.getElementById("text-input");
      if (textInput) {
        textInput.value =
          "xAI just released Grok updates with stronger real-time reasoning and 3x faster structured JSON output for developer APIs. #Grok #xAI\n\n" +
          "Developers can now build lightweight intelligence pipelines without heavy scraping infrastructure. We expect adoption across open-source research tools to grow by 40% in 2026.";
        textInput.focus();
      }
    });
  }

  // Analyze form submit
  const form = document.getElementById("analyze-form");
  const statusBox = document.getElementById("status-box");
  function showStatus(msg, kind) {
    if (!statusBox) return;
    statusBox.textContent = msg;
    statusBox.className = "status-box " + (kind || "info");
  }

  if (form) {
    form.addEventListener("submit", async function (e) {
      e.preventDefault();
      const urlInput = document.getElementById("url-input");
      const textInput = document.getElementById("text-input");
      const forceOffline = document.getElementById("force-offline");
      const submitBtn = document.getElementById(
        activeTab === "url" ? "analyze-submit" : "analyze-text-submit"
      );

      const payload = {
        url_or_id: activeTab === "url" && urlInput ? urlInput.value.trim() : null,
        pasted_text: activeTab === "text" && textInput ? textInput.value.trim() : null,
        use_cache: true,
        force_offline: Boolean(forceOffline && forceOffline.checked)
      };

      if (submitBtn) submitBtn.disabled = true;
      showStatus(I18N[currentLang].status_analyzing, "info");

      try {
        const resp = await fetch("/api/analyze", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (!resp.ok) {
          const msg = data.message || data.detail || "Request failed.";
          const details = data.details ? " (" + data.details + ")" : "";
          showStatus(msg + details, "error");
          if (data.paste_fallback_recommended && activeTab === "url") {
            switchTab("text");
            showStatus(msg + " — " + I18N[currentLang].fallback_prompt, "error");
          }
          return;
        }
        window.location.href = data.permalink || "/r/" + data.id;
      } catch (err) {
        showStatus("Network error: " + String(err), "error");
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  // Copy Markdown button on report page
  const copyBtn = document.getElementById("copy-md-btn");
  if (copyBtn) {
    copyBtn.addEventListener("click", async function () {
      const rawMd = document.getElementById("raw-markdown");
      if (!rawMd) return;
      try {
        await navigator.clipboard.writeText(rawMd.value);
        const orig = copyBtn.textContent;
        copyBtn.textContent = I18N[currentLang].status_copied;
        setTimeout(function () {
          copyBtn.textContent = orig;
        }, 1800);
      } catch (_err) {
        rawMd.classList.remove("hidden");
        rawMd.select();
      }
    });
  }
})();
