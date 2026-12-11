// ==UserScript==
// @name         JJYB 后端发现(postMessage 兜底)
// @namespace    local.doubao.assistant.discovery
// @version      0.2.0
// @description  admin/home SPA 检测到自己是 JJYB 页面时发 window.postMessage,
//               discovery.js 收到后写 chrome.storage.local — 给 popup 主动推断做兜底
// @author       JJYB
// @run-at       document_start
// @license      MIT
// ==/UserScript==

(function () {
    'use strict';

    // ponytail: 只信来自同 window 的 JJYB 应用消息,不响应任何外部网页的 postMessage
    function handleMessage(event) {
        if (event.source !== window) return;
        const data = event.data;
        if (!data || data.source !== 'jjyb-app' || data.type !== 'JJYB_BACKEND_URL') return;
        const url = String(data.url || '').trim().replace(/\/+$/, '');
        if (!url) return;
        const token = String(data.token || '').trim();
        const payload = { backendUrl: url };
        if (token) payload.backendToken = token;
        try {
            chrome.storage.local.set(payload, () => { void chrome.runtime.lastError; });
        } catch (e) { /* ignore */ }
    }

    // ponytail: 注册一次就够 — run_at document_start 保证 listener 先到位
    if (!window.__jjybDiscoveryListenerInstalled) {
        window.__jjybDiscoveryListenerInstalled = true;
        window.addEventListener('message', handleMessage);
    }
})();
