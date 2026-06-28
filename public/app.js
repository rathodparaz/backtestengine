// State and Configuration variables
let activeBacktestResult = null;
let activeBacktestRequest = null;
let currentChartTab = "equity";
let cacheInventory = [];
let activeCurrency = "INR";

// Currency helpers (default INR; the engine is built for Indian markets).
function currencySymbol(code) {
    if (code === "USD") return "$";
    if (code === "INR") return "₹";
    return (code || "") + " ";
}
function fmtMoney(val) {
    const num = Number(val);
    if (!isFinite(num)) return "-";
    return `${currencySymbol(activeCurrency)}${num.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

// DOM Element References
const navButtons = document.querySelectorAll(".nav-links .nav-btn");
const tabPanels = document.querySelectorAll(".tab-panel");
const chartTabs = document.querySelectorAll(".chart-tabs .chart-tab");
const assetSelectorWrap = document.querySelector(".asset-selector-wrap");
const candlestickAssetPicker = document.getElementById("candlestick-asset-picker");

// Initialize Lucide Icons
function initIcons() {
    if (window.lucide) {
        window.lucide.createIcons();
    }
}

// 1. Tab Navigation System
navButtons.forEach(btn => {
    btn.addEventListener("click", () => {
        const targetTab = btn.getAttribute("data-tab");
        
        // Update nav buttons
        navButtons.forEach(b => b.classList.remove("active"));
        btn.classList.add("active");

        // Update panels
        tabPanels.forEach(panel => {
            if (panel.id === targetTab) {
                panel.classList.add("active");
            } else {
                panel.classList.remove("active");
            }
        });

        // Trigger updates if entering certain pages
        if (targetTab === "data-manager") {
            refreshCacheList();
        }
        
        // Re-render plotly if tab changed back to dashboard
        if (targetTab === "dashboard" && activeBacktestResult) {
            renderPlotlyCharts();
        }
    });
});

// Toggle Chart tabs (Equity, Drawdown, Candlestick)
chartTabs.forEach(tab => {
    tab.addEventListener("click", () => {
        chartTabs.forEach(t => t.classList.remove("active"));
        tab.classList.add("active");
        currentChartTab = tab.getAttribute("data-chart");
        
        if (currentChartTab === "candlestick") {
            assetSelectorWrap.style.display = "block";
        } else {
            assetSelectorWrap.style.display = "none";
        }
        
        renderPlotlyCharts();
    });
});

candlestickAssetPicker.addEventListener("change", () => {
    if (currentChartTab === "candlestick") {
        renderPlotlyCharts();
    }
});

// 2. Settings & Credentials Persistence
function loadStoredCredentials() {
    const keys = ["ai-provider", "ai-api-key", "dhan-client-id", "dhan-access-token"];
    keys.forEach(k => {
        const val = localStorage.getItem(k);
        const el = document.getElementById(k);
        if (val && el) {
            el.value = val;
        }
    });

    const configKeys = ["cfg-capital", "cfg-slippage", "cfg-commission-model", "cfg-commission-value", "cfg-product-type", "cfg-currency"];
    configKeys.forEach(k => {
        const val = localStorage.getItem(k);
        const el = document.getElementById(k);
        if (val && el) {
            el.value = val;
        }
    });
}

function saveCredentials() {
    const keys = ["ai-provider", "ai-api-key", "dhan-client-id", "dhan-access-token"];
    keys.forEach(k => {
        const el = document.getElementById(k);
        if (el) {
            localStorage.setItem(k, el.value);
        }
    });
}

// Show/hide Dhan credentials inputs based on source select
document.getElementById("data-source").addEventListener("change", (e) => {
    const wrapper = document.getElementById("dhan-creds-wrap");
    if (e.target.value === "dhan") {
        wrapper.style.display = "block";
    } else {
        wrapper.style.display = "none";
    }
});

// 3. API Actions
async function refreshCacheList() {
    try {
        const response = await fetch("/api/data/list");
        const res = await response.json();
        cacheInventory = res.datasets || [];
        
        const tbody = document.querySelector("#cache-table tbody");
        tbody.innerHTML = "";

        if (cacheInventory.length === 0) {
            tbody.innerHTML = `<tr class="empty-row"><td colspan="6">No files stored. Ingest stock or crypto data first.</td></tr>`;
            return;
        }

        cacheInventory.forEach(item => {
            const startStr = item.start ? item.start.split("T")[0] : "N/A";
            const endStr = item.end ? item.end.split("T")[0] : "N/A";
            
            const tr = document.createElement("tr");
            tr.innerHTML = `
                <td><strong>${item.symbol}</strong></td>
                <td><span class="tag">${item.source.toUpperCase()}</span></td>
                <td>${item.rows.toLocaleString()}</td>
                <td>${startStr} to ${endStr}</td>
                <td><span class="status-tag status-${item.audit_status.toLowerCase()}">${item.audit_status}</span></td>
                <td style="font-family: monospace; font-size: 0.75rem;">${item.filename}</td>
            `;
            tbody.appendChild(tr);
        });

        // Update symbols picker on candlestick chart tab
        updateAssetPicker();
    } catch (e) {
        writeTerminalLog(`[ERROR] Failed to refresh local file cache list: ${e.message}`, "error");
    }
}

function updateAssetPicker() {
    const picker = document.getElementById("candlestick-asset-picker");
    const previousSelected = picker.value;
    picker.innerHTML = "";
    
    const uniqueSymbols = [...new Set(cacheInventory.map(item => item.symbol))];
    uniqueSymbols.forEach(symbol => {
        const opt = document.createElement("option");
        opt.value = symbol;
        opt.textContent = symbol;
        picker.appendChild(opt);
    });

    if (previousSelected && uniqueSymbols.includes(previousSelected)) {
        picker.value = previousSelected;
    }
}

// Fetch (ingest) data click handler
document.getElementById("btn-fetch-data").addEventListener("click", async () => {
    const symbol = document.getElementById("data-symbol").value.trim();
    if (!symbol) {
        alert("Please enter a ticker symbol.");
        return;
    }
    
    const btn = document.getElementById("btn-fetch-data");
    const originalText = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<div class="progress-spinner"></div> Ingesting Data...`;
    
    saveCredentials();

    const payload = {
        symbol: symbol,
        start_date: document.getElementById("data-start").value,
        end_date: document.getElementById("data-end").value,
        source: document.getElementById("data-source").value,
        dhan_client_id: document.getElementById("dhan-client-id").value,
        dhan_access_token: document.getElementById("dhan-access-token").value
    };

    try {
        const response = await fetch("/api/data/fetch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const res = await response.json();
        
        if (res.success) {
            writeTerminalLog(`[SYSTEM] Successfully fetched and audited ${res.symbol}. Candle rows: ${res.rows}. Status: ${res.audit.status}`, "system");
            if (res.audit.status !== "PASS") {
                writeTerminalLog(`[WARNING] Audit results details: ${JSON.stringify(res.audit.checks)}`, "error");
            }
            alert(`Data ingestion successful!\nSymbol: ${res.symbol}\nBars: ${res.rows}\nAudit Status: ${res.audit.status}`);
            refreshCacheList();
        } else {
            alert(`Ingestion failed: ${res.detail || "Unknown error"}`);
        }
    } catch (err) {
        alert(`Request failed: ${err.message}`);
    } finally {
        btn.disabled = false;
        btn.innerHTML = originalText;
    }
});

// Fetch YouTube Transcript click handler
document.getElementById("btn-fetch-yt").addEventListener("click", async () => {
    const url = document.getElementById("yt-url").value.trim();
    if (!url) {
        alert("Please enter a YouTube video URL.");
        return;
    }
    
    const progressEl = document.getElementById("yt-progress");
    progressEl.style.display = "flex";
    
    try {
        const response = await fetch("/api/extract-youtube-strategy", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ url: url })
        });
        const res = await response.json();
        if (res.success) {
            // Put transcript directly in strategy prompt text area
            const promptArea = document.getElementById("strategy-prompt");
            promptArea.value = `Translate this YouTube video strategy transcript into a working Python Strategy subclass:\n\n${res.transcript.substring(0, 4000)}...`;
            alert("YouTube video transcript extracted successfully! View prompt panel.");
        } else {
            alert(`YouTube Fetch failed: ${res.detail}`);
        }
    } catch (e) {
        alert(`Extraction failed: ${e.message}`);
    } finally {
        progressEl.style.display = "none";
    }
});

// AI Strategy Generation
document.getElementById("btn-generate-strategy").addEventListener("click", async () => {
    const prompt = document.getElementById("strategy-prompt").value.trim();
    if (!prompt) {
        alert("Please write a trading strategy description or paste a YouTube transcript first.");
        return;
    }
    
    const btn = document.getElementById("btn-generate-strategy");
    const originalText = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = `<div class="progress-spinner"></div> Writing Python Code...`;
    
    saveCredentials();

    const payload = {
        prompt: prompt,
        provider: document.getElementById("ai-provider").value,
        api_key: document.getElementById("ai-api-key").value
    };

    try {
        const response = await fetch("/api/generate-strategy", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const res = await response.json();
        
        if (res.success) {
            document.getElementById("code-editor").value = res.code;
            
            // Handle Linter warnings
            const linterPanel = document.getElementById("linter-panel");
            const linterList = document.getElementById("linter-errors");
            linterList.innerHTML = "";
            
            if (res.linter_warnings && res.linter_warnings.length > 0) {
                linterPanel.style.display = "block";
                res.linter_warnings.forEach(w => {
                    const li = document.createElement("li");
                    li.textContent = w;
                    linterList.appendChild(li);
                });
                writeTerminalLog(`[WARNING] Strategy static audit warnings detected!`, "error");
            } else {
                linterPanel.style.display = "none";
                writeTerminalLog(`[SYSTEM] Strategy static analysis passed. Linter clean.`, "system");
            }
            
            // Switch tabs to make code visible
            alert("Trading strategy generated successfully! Review code on workspace.");
        } else {
            alert(`AI Generation failed: ${res.error || "Unknown error"}`);
        }
    } catch (e) {
        alert(`AI Request crashed: ${e.message}`);
    } finally {
        btn.disabled = false;
        btn.innerHTML = originalText;
    }
});

// Run Backtest Event Action
const runButtons = document.querySelectorAll(".btn-run-backtest");
runButtons.forEach(btn => {
    btn.addEventListener("click", runBacktest);
});

async function runBacktest() {
    const code = document.getElementById("code-editor").value.trim();
    if (!code) {
        alert("Please load or write a Python Strategy script inside the workspace editor first.");
        return;
    }

    // Capture global settings configs
    const capital = parseFloat(document.getElementById("cfg-capital").value) || 100000;
    const slippage = parseFloat(document.getElementById("cfg-slippage").value) || 5.0;
    const commModel = document.getElementById("cfg-commission-model").value;
    const commValue = parseFloat(document.getElementById("cfg-commission-value").value) || 0.0;
    const productType = (document.getElementById("cfg-product-type") || {}).value || "EQUITY_DELIVERY";
    const currency = (document.getElementById("cfg-currency") || {}).value || "INR";
    activeCurrency = currency;
    
    // Auto-scan unique symbols loaded in cache to run against
    if (cacheInventory.length === 0) {
        await refreshCacheList();
    }
    
    const uniqueSymbols = [...new Set(cacheInventory.map(item => item.symbol))];
    if (uniqueSymbols.length === 0) {
        alert("No price history data available in local database. Please ingest some stocks first via 'Data Manager' tab.");
        return;
    }

    // Determine backtest time bounds based on cache inventory ranges
    // For simplicity, we search for the intersection dates of all elements or standard range
    let startDate = "2024-01-01";
    let endDate = "2024-12-31";
    if (cacheInventory.length > 0) {
        // extract minimum date boundary
        const starts = cacheInventory.map(item => new Date(item.start)).filter(d => !isNaN(d));
        const ends = cacheInventory.map(item => new Date(item.end)).filter(d => !isNaN(d));
        if (starts.length > 0) {
            startDate = new Date(Math.max(...starts)).toISOString().split("T")[0];
            endDate = new Date(Math.min(...ends)).toISOString().split("T")[0];
        }
    }

    runButtons.forEach(b => {
        b.disabled = true;
        b.innerHTML = `<div class="progress-spinner"></div> Simulating...`;
    });

    writeTerminalLog("[SYSTEM] Initiating event-driven bar-by-bar simulation...", "system");

    activeBacktestRequest = {
        code: code,
        symbols: uniqueSymbols,
        initial_capital: capital,
        slippage_bps: slippage,
        commission_model: commModel,
        commission_value: commValue,
        product_type: productType,
        currency: currency,
        start_date: startDate,
        end_date: endDate
    };

    try {
        const response = await fetch("/api/backtest", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(activeBacktestRequest)
        });
        const res = await response.json();
        
        if (res.success) {
            activeBacktestResult = res;
            activeCurrency = res.currency || currency;
            writeTerminalLog(`[SYSTEM] Backtest complete (${res.product_type || productType}, ${activeCurrency}). Rendering stats and charts...`, "system");
            
            // Print last logs to terminal log window
            res.logs.forEach(logLine => {
                let cls = "";
                if (logLine.includes("Filled")) cls = "fill";
                if (logLine.includes("Error") || logLine.includes("Constraint")) cls = "error";
                writeTerminalLog(logLine, cls);
            });

            // Update UI elements
            updateMetricsDashboard(res.metrics);
            updateTradesTable(res.trades);
            
            // Plot interactive curves
            document.getElementById("chart-placeholder").style.display = "none";
            document.getElementById("plotly-chart").style.display = "block";
            renderPlotlyCharts();

            // Trigger AI review automatically
            triggerAIReviewCritique();

            // Switch view to dashboard tab
            const dashBtn = document.querySelector('[data-tab="dashboard"]');
            if (dashBtn) dashBtn.click();
            
        } else {
            alert(`Backtest failed:\n${res.errors.join("\n")}`);
            writeTerminalLog(`[ERROR] Backtest run crashed: ${res.errors.join(", ")}`, "error");
        }
    } catch (err) {
        alert(`Backtest request crashed: ${err.message}`);
    } finally {
        runButtons.forEach(b => {
            b.disabled = false;
            b.innerHTML = b.classList.contains("btn-primary") ? 
                `<i data-lucide="play-circle"></i> Run Backtest` : 
                `<i data-lucide="play"></i> Run Strategy`;
        });
        initIcons();
    }
}

// 4. GUI Rendering Functions
function writeTerminalLog(text, className = "") {
    const term = document.getElementById("terminal-output");
    const div = document.createElement("div");
    div.className = `terminal-line ${className}`;
    div.textContent = text;
    term.appendChild(div);
    term.scrollTop = term.scrollHeight; // Auto-scroll
}

document.querySelector(".btn-clear-terminal").addEventListener("click", () => {
    document.getElementById("terminal-output").innerHTML = `<div class="terminal-line system">[SYSTEM] Terminal logs cleared. Ready.</div>`;
});

function updateMetricsDashboard(metrics) {
    const num = (v) => (typeof v === "number" && isFinite(v) ? v : 0);
    const fmtPct = (val) => `${(num(val) * 100).toFixed(2)}%`;

    document.getElementById("val-total-return").textContent = fmtPct(metrics.total_return);
    document.getElementById("val-cagr").textContent = fmtPct(metrics.cagr);
    document.getElementById("val-sharpe").textContent = num(metrics.sharpe_ratio).toFixed(2);
    document.getElementById("val-sortino").textContent = num(metrics.sortino_ratio).toFixed(2);
    document.getElementById("val-max-dd").textContent = fmtPct(metrics.max_drawdown);
    document.getElementById("val-calmar").textContent = num(metrics.calmar_ratio).toFixed(2);
    document.getElementById("val-win-rate").textContent = fmtPct(metrics.win_rate);
    document.getElementById("val-profit-factor").textContent = num(metrics.profit_factor).toFixed(2);
    document.getElementById("val-n-trades").textContent = `${num(metrics.n_trades)} Trades`;

    // Apply colored tags based on sign
    const signColor = (id, val) => {
        const el = document.getElementById(id);
        el.className = "card-value";
        if (val > 0) el.classList.add("text-emerald");
        else if (val < 0) el.classList.add("text-rose");
    };
    signColor("val-total-return", metrics.total_return);
    signColor("val-cagr", metrics.cagr);
}

function updateTradesTable(trades) {
    const tbody = document.querySelector("#trades-table tbody");
    tbody.innerHTML = "";

    if (trades.length === 0) {
        tbody.innerHTML = `<tr class="empty-row"><td colspan="8">No trades executed in this backtest.</td></tr>`;
        return;
    }

    trades.forEach(t => {
        const tr = document.createElement("tr");
        const pnlCls = t.pnl > 0 ? "text-emerald" : "text-rose";
        const sideCls = t.side === "LONG" ? "text-cyan" : "text-violet";
        
        tr.innerHTML = `
            <td><strong>${t.symbol}</strong></td>
            <td><span class="${sideCls}" style="font-weight:700;">${t.side}</span></td>
            <td>${t.qty}</td>
            <td>${fmtMoney(t.entry_price)}</td>
            <td>${fmtMoney(t.exit_price)}</td>
            <td class="${pnlCls}"><strong>${fmtMoney(t.pnl)}</strong></td>
            <td class="${pnlCls}">${t.pnl_pct.toFixed(2)}%</td>
            <td style="font-size:0.8rem; color:var(--text-sub);">${t.exit_time}</td>
        `;
        tbody.appendChild(tr);
    });
}

// 5. Interactive Plotly Charts Render
function renderPlotlyCharts() {
    if (!activeBacktestResult) return;

    const divId = "plotly-chart";
    const curve = activeBacktestResult.equity_curve;
    
    // Timestamps
    const dates = curve.map(c => c.timestamp);

    const layoutDefaults = {
        paper_bgcolor: "rgba(0,0,0,0)",
        plot_bgcolor: "rgba(0,0,0,0)",
        font: { family: "Outfit, sans-serif", color: "#f1f5f9" },
        xaxis: {
            gridcolor: "rgba(255,255,255,0.03)",
            linecolor: "rgba(255,255,255,0.08)",
            tickfont: { color: "#94a3b8" }
        },
        yaxis: {
            gridcolor: "rgba(255,255,255,0.03)",
            linecolor: "rgba(255,255,255,0.08)",
            tickfont: { color: "#94a3b8" }
        },
        margin: { t: 20, r: 20, b: 40, l: 60 },
        showlegend: true,
        legend: { x: 0, y: 1.1, orientation: "h" }
    };

    if (currentChartTab === "equity") {
        const equityTrace = {
            x: dates,
            y: curve.map(c => c.equity),
            type: "scatter",
            mode: "lines",
            name: "Portfolio Net Asset Value",
            line: { color: "#00f2fe", width: 2.5 }
        };
        
        const cashTrace = {
            x: dates,
            y: curve.map(c => c.cash),
            type: "scatter",
            mode: "lines",
            name: "Unallocated Cash",
            line: { color: "#667eea", width: 1.5, dash: "dash" }
        };

        const layout = { ...layoutDefaults };
        layout.yaxis = { ...layoutDefaults.yaxis, title: `Balance (${currencySymbol(activeCurrency)} ${activeCurrency})` };

        Plotly.newPlot(divId, [equityTrace, cashTrace], layout, { responsive: true });

    } else if (currentChartTab === "drawdown") {
        // Calculate drawdown percentage series
        const equities = curve.map(c => c.equity);
        let maxVal = equities[0];
        const dds = [];
        
        for (let i = 0; i < equities.length; i++) {
            if (equities[i] > maxVal) maxVal = equities[i];
            const dd = maxVal > 0 ? (equities[i] - maxVal) / maxVal : 0.0;
            dds.push(dd * 100);
        }

        const ddTrace = {
            x: dates,
            y: dds,
            type: "scatter",
            mode: "lines",
            fill: "tozeroy",
            fillcolor: "rgba(255, 42, 133, 0.1)",
            name: "Drawdown %",
            line: { color: "#ff2a85", width: 2 }
        };

        const layout = { ...layoutDefaults };
        layout.yaxis.title = "Drawdown %";
        layout.yaxis.ticksuffix = "%";
        
        Plotly.newPlot(divId, [ddTrace], layout, { responsive: true });

    } else if (currentChartTab === "candlestick") {
        const activeAsset = candlestickAssetPicker.value;
        if (!activeAsset) {
            Plotly.newPlot(divId, [], { ...layoutDefaults, title: "No Asset selected" });
            return;
        }

        // Fetch prices from backend cache or reconstruct from active backtest log values.
        // In this implementation, we will query standard prices.
        // To build a candlestick plot, we can request the API to return the raw historical prices for the symbol.
        // We will build a helper endpoint or load it directly. Since cacheInventory contains the cached files,
        // we can fetch the series or retrieve them. Since we have all prices saved in local parquet,
        // we can write a quick endpoint to read the candles for candlestick plotting.
        // Let's implement a clean fetch for symbol prices.
        fetchSymbolCandlesAndPlot(activeAsset, layoutDefaults);
    }
}

async function fetchSymbolCandlesAndPlot(symbol, layout) {
    try {
        const reqPayload = {
            symbol: symbol,
            start_date: activeBacktestRequest.start_date,
            end_date: activeBacktestRequest.end_date
        };
        
        // Use backend load endpoint by reading Parquet files
        // We will mock this or fetch it. Since the backtester has a data layer,
        // we can call a lightweight GET endpoint, or fetch yfinance details again.
        // Let's call `/api/data/fetch` to get the Parquet details. Wait, `/api/data/fetch` downloads data.
        // Let's write a route `POST /api/data/get-bars` or load from our cache list.
        // Instead of fetching new data, let's write the route. Or we can just read the data from yfinance directly.
        // Better yet: we can add a route `POST /api/data/get-candles` in `main.py`!
        // Let's see if we have `POST /api/data/get-candles`. Wait! We didn't define it in main.py, but we can do it,
        // or we can read the dataframe details. Let's look at how we can implement this easily.
        // Let's fetch the data directly by requesting it or fetching the yfinance details on client side if possible,
        // but calling the backend is much cleaner. Let's make an API call to the backend. We'll write the API in `main.py`
        // later or adjust it. Wait! Let's check: can we just get it from `/api/data/fetch`? No, `/api/data/fetch`
        // downloads data and returns a summary. Let's look at how we can add a route in `main.py` to get the raw candles
        // for plotting, or we can fetch them. Let's make a request to a endpoint `POST /api/data/candles`.
        
        const response = await fetch("/api/data/candles", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ symbol: symbol, start_date: activeBacktestRequest.start_date, end_date: activeBacktestRequest.end_date })
        });
        
        if (!response.ok) {
            // fallback
            writeTerminalLog(`[WARNING] Candlestick chart requires '/api/data/candles' endpoint.`, "error");
            return;
        }
        
        const data = await response.json();
        if (!data.success || !data.candles || data.candles.length === 0) return;
        
        const candles = data.candles;
        const xDates = candles.map(c => c.timestamp);
        
        const traceCandles = {
            x: xDates,
            open: candles.map(c => c.open),
            high: candles.map(c => c.high),
            low: candles.map(c => c.low),
            close: candles.map(c => c.close),
            type: "candlestick",
            name: symbol,
            increasing: { line: { color: "#05d5a1" } },
            decreasing: { line: { color: "#ff2a85" } }
        };

        // Filter trades for this symbol
        const symbolTrades = activeBacktestResult.trades.filter(t => t.symbol === symbol);
        
        // Buy markers (entry for Longs, exit for Shorts)
        const buyTrades = symbolTrades.filter(t => (t.side === "LONG"));
        const buyExits = symbolTrades.filter(t => (t.side === "SHORT")); // buy back to cover short
        
        const traceBuyMarkers = {
            x: buyTrades.map(t => t.entry_time),
            y: buyTrades.map(t => t.entry_price),
            mode: "markers",
            type: "scatter",
            name: "Buy (Long Entry)",
            marker: { symbol: "triangle-up", color: "#00f2fe", size: 12, line: { width: 1, color: "#fff" } }
        };
        
        const traceSellMarkers = {
            x: buyTrades.map(t => t.exit_time),
            y: buyTrades.map(t => t.exit_price),
            mode: "markers",
            type: "scatter",
            name: "Sell (Long Exit)",
            marker: { symbol: "triangle-down", color: "#ff2a85", size: 12, line: { width: 1, color: "#fff" } }
        };

        const customLayout = { ...layout };
        customLayout.xaxis.rangeslider = { visible: false }; // Disable default rangeslider
        
        Plotly.newPlot("plotly-chart", [traceCandles, traceBuyMarkers, traceSellMarkers], customLayout, { responsive: true });
        
    } catch (e) {
        writeTerminalLog(`[ERROR] Candlestick chart loading failed: ${e.message}`, "error");
    }
}

// 6. AI Review Critique Request
async function triggerAIReviewCritique() {
    if (!activeBacktestResult) return;

    const critiqueSec = document.getElementById("critique-section");
    const critiqueText = document.getElementById("critique-text");
    critiqueSec.style.display = "block";
    critiqueText.textContent = "Requesting quantitative risk analysis critique from AI model...";

    saveCredentials();

    const payload = {
        metrics: activeBacktestResult.metrics,
        code: activeBacktestRequest.code,
        provider: document.getElementById("ai-provider").value,
        api_key: document.getElementById("ai-api-key").value
    };

    try {
        const response = await fetch("/api/analyze-results", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const res = await response.json();
        
        if (res.success) {
            critiqueText.innerHTML = formatAIResponse(res.critique);
        } else {
            critiqueText.textContent = `Could not generate critique review: ${res.detail}`;
        }
    } catch (e) {
        critiqueText.textContent = `Error connecting to AI critique endpoint: ${e.message}`;
    }
}

function formatAIResponse(text) {
    // Simple markdown list parser for HTML display
    return text
        .replace(/\n/g, "<br>")
        .replace(/\*\*(.*?)\*\*/g, "<strong>$1</strong>")
        .replace(/\*(.*?)\*/g, "<em>$1</em>")
        .replace(/`([^`]+)`/g, "<code class='inline-code'>$1</code>");
}

// Save custom settings
document.getElementById("btn-save-settings").addEventListener("click", () => {
    localStorage.setItem("cfg-capital", document.getElementById("cfg-capital").value);
    localStorage.setItem("cfg-slippage", document.getElementById("cfg-slippage").value);
    localStorage.setItem("cfg-commission-model", document.getElementById("cfg-commission-model").value);
    localStorage.setItem("cfg-commission-value", document.getElementById("cfg-commission-value").value);
    localStorage.setItem("cfg-product-type", document.getElementById("cfg-product-type").value);
    localStorage.setItem("cfg-currency", document.getElementById("cfg-currency").value);
    alert("Configurations saved to local storage!");
});

document.getElementById("btn-refresh-cache").addEventListener("click", refreshCacheList);

// App Entry initialization
document.addEventListener("DOMContentLoaded", () => {
    loadStoredCredentials();
    refreshCacheList();
    initIcons();
    writeTerminalLog("[SYSTEM] Backtesting engine client running at port 8000.", "system");
});
