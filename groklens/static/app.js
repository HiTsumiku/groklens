(function () {
  "use strict";

  const I18N = {
    en: {
      brand_tag: "X Intelligence",
      nav_home: "Analyze",
      nav_history: "History",
      nav_about: "How it works",
      footer_desc: "GrokLens — Open-source X thread reconstruction & intelligence powered by Grok.",
      hero_title: "Turn any X post or thread into a structured intelligence brief.",
      hero_sub: "Fetches the post, any quoted post, and reply parents without an X API key — then summarizes claims, tone, entities, and follow-up questions with Grok or a local fallback.",
      tab_url: "X Post URL / ID",
      tab_text: "Paste Text Fallback",
      label_url: "X / Twitter Status URL or Numeric ID",
      btn_analyze: "Analyze",
      hint_url: "Accepts x.com, twitter.com, or numeric tweet IDs. Results are cached in SQLite.",
      btn_sample: "Try sample text",
      label_text: "Paste X post or thread text (separate posts in a thread with blank lines)",
      btn_analyze_text: "Analyze Pasted Text",
      opt_force_offline: "Force offline mode (local extractive summary + EN/ZH word list)",
      recent_heading: "Recent Intelligence Reports",
      view_all: "View all →",
      empty_recent: "No reports yet. Paste an X link or text above to run your first one.",
      about_heading: "How It Works (and Current Limits)",
      back_home: "← New Analysis",
      pasted_report_title: "Pasted Text Report",
      btn_copy_md: "Copy Markdown",
      sec_tldr: "TL;DR",
      sec_key_points: "Key Points",
      sec_claims: "Notable Claims & Stance",
      sec_why: "Why It Matters",
      sec_questions: "Follow-Up Questions",
      sec_thread: "Fetched Conversation",
      thread_parents: "Parent Chain",
      thread_focal: "Focal Post",
      thread_quoted: "Quoted Post",
      thread_self: "Author Self-Thread",
      sec_sentiment: "Sentiment",
      sec_entities: "Entities",
      ent_people: "People",
      ent_orgs: "Organizations",
      ent_topics: "Topics",
      sec_stats: "Stats",
      stat_posts: "Posts",
      stat_words: "Words",
      stat_likes: "Likes",
      stat_reposts: "Reposts",
      stat_replies: "Replies",
      stat_views: "Views",
      ent_links: "Links",
      empty_history: "No reports saved yet.",
      prev_page: "← Previous",
      next_page: "Next →",
      status_analyzing: "Fetching and summarizing...",
      status_copied: "Copied Markdown!",
      fallback_prompt: "Could not fetch that post from X. Switched to Paste Text so you can paste the content directly."
    },
    zh: {
      brand_tag: "X 帖子情报分析",
      nav_home: "分析",
      nav_history: "历史记录",
      nav_about: "原理与限制",
      footer_desc: "GrokLens — 基于 Grok 的开源 X 串文重构与情报分析工具。",
      hero_title: "将任意 X 帖子或长串文转化为结构化情报简报。",
      hero_sub: "无需 X 账号或 API Key，抓回原帖、引用帖和向上回复链，再用 Grok 或本地离线规则提炼要点、立场、情绪和实体。",
      tab_url: "X 链接 / 帖子 ID",
      tab_text: "直接粘贴原文",
      label_url: "X / Twitter 帖子链接或数字 ID",
      btn_analyze: "开始分析",
      hint_url: "支持 x.com、twitter.com 链接或纯数字 ID，抓取结果会缓存在本地 SQLite。",
      btn_sample: "填入示例",
      label_text: "粘贴帖子或长串文正文（多条之间用空行隔开）",
      btn_analyze_text: "分析粘贴内容",
      opt_force_offline: "强制离线模式（本地抽取摘要 + 中英词表情绪打分）",
      recent_heading: "最近生成的报告",
      view_all: "全部记录 →",
      empty_recent: "还没有报告。在上面贴个 X 链接或文本试一下。",
      about_heading: "工作原理与当前限制",
      back_home: "← 新建分析",
      pasted_report_title: "粘贴文本分析",
      btn_copy_md: "复制 Markdown",
      sec_tldr: "一句话总结",
      sec_key_points: "要点",
      sec_claims: "主要观点与立场",
      sec_why: "背景与影响",
      sec_questions: "可继续追问",
      sec_thread: "抓到的对话上下文",
      thread_parents: "上级回复链",
      thread_focal: "目标主贴",
      thread_quoted: "引用原帖",
      thread_self: "作者后续串文",
      sec_sentiment: "情绪倾向",
      sec_entities: "提到的实体",
      ent_people: "人物 / 账号",
      ent_orgs: "机构 / 项目",
      ent_topics: "主题 / 标签",
      sec_stats: "数据统计",
      stat_posts: "帖数",
      stat_words: "词数",
      stat_likes: "点赞",
      stat_reposts: "转发",
      stat_replies: "回复",
      stat_views: "浏览",
      ent_links: "链接",
      empty_history: "还没有保存的报告。",
      prev_page: "← 上一页",
      next_page: "下一页 →",
      status_analyzing: "正在抓取并生成报告...",
      status_copied: "已复制 Markdown",
      fallback_prompt: "没能从 X 抓到这条帖子，已切到粘贴模式，你可以直接把原文贴进来分析。"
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
          "xAI shipped Grok 4.7 with JSON schema mode and a 500k context window. #Grok #xAI\n\n" +
          "Handy for small tools that want structured output without heavy scraping setups. Expect more OSS utilities built around it in 2026.";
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
