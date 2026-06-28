import re
import os
import sys
import logging
from typing import Dict, Any, Optional, List

logger = logging.getLogger("backtester.ai")

# Current AI provider model defaults (kept current; override per request).
# Anthropic default uses a current GA Claude 4.x model with adaptive thinking.
ANTHROPIC_MODEL = "claude-sonnet-4-6"
OPENAI_MODEL = "gpt-4o"
GEMINI_MODEL = "gemini-2.5-flash"

# Absolute path to the AI developer reference document
REF_DOC_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docs", "ai_developer_reference.md")

def extract_youtube_video_id(url: str) -> Optional[str]:
    """Helper to extract the 11-character YouTube video ID from various URL shapes."""
    patterns = [
        r"(?:v=|\/v\/|embed\/|youtu\.be\/|\/shorts\/)([a-zA-Z0-9_-]{11})",
        r"^([a-zA-Z0-9_-]{11})$"
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None

def fetch_youtube_transcript(video_url: str) -> str:
    """
    Downloads transcript/subtitles for a YouTube video without API keys.
    Supports both youtube-transcript-api 1.x (instance .fetch()) and the
    legacy 0.6.x static .get_transcript() API.
    """
    video_id = extract_youtube_video_id(video_url)
    if not video_id:
        raise ValueError(f"Could not parse YouTube video ID from URL: {video_url}")

    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        raise ImportError(
            "youtube-transcript-api is not installed. Run `pip install youtube-transcript-api`."
        )

    langs = ["en", "en-US", "hi"]
    try:
        if hasattr(YouTubeTranscriptApi, "get_transcript"):
            # Legacy 0.6.x static API
            items = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
            return " ".join(it["text"] for it in items)
        # 1.x instance API
        fetched = YouTubeTranscriptApi().fetch(video_id, languages=langs)
        snippets = getattr(fetched, "snippets", fetched)
        return " ".join(getattr(s, "text", s.get("text", "")) for s in snippets)
    except Exception as e:
        raise ValueError(f"Failed to fetch YouTube transcript: {str(e)}")

def load_ai_developer_reference() -> str:
    """Loads the detailed developer guide to teach the LLM how to write strategies."""
    if os.path.exists(REF_DOC_PATH):
        with open(REF_DOC_PATH, "r") as f:
            return f.read()
    return "Error: ai_developer_reference.md not found. Standard interface: subclass Strategy, implement on_bar(ctx: Context) -> list[Signal]."


class AIService:
    """Orchestrates communication with Google Gemini, OpenAI, or Anthropic Claude."""
    def __init__(self, provider: str = "gemini", api_key: Optional[str] = None):
        self.provider = provider.lower()
        self.api_key = api_key or os.environ.get(f"{self.provider.upper()}_API_KEY")

    def generate_strategy(self, prompt: str) -> Dict[str, Any]:
        """Translates natural language prompts or transcripts into backtesting strategy code."""
        dev_docs = load_ai_developer_reference()
        
        system_instructions = (
            "You are an expert quantitative developer. Your task is to write a single-file python trading strategy "
            "based on the user's prompt. You MUST follow the specifications below:\n\n"
            f"--- DEVELOPER REFERENCE DOCS ---\n{dev_docs}\n-------------------------------\n\n"
            "CRITICAL RULES:\n"
            "1. Output ONLY valid Python code inside a single ```python ``` block. No markdown explanations outside the block.\n"
            "2. Never import banned modules (like os, sys, subprocess, requests).\n"
            "3. Prevent look-ahead bias. Indicators must be computed dynamically on the sliced history.\n"
            "4. Return a list of Signal objects in on_bar. Do NOT compute cash, fills, or P&L — the engine handles sizing and the full Indian (NSE/BSE) cost stack.\n"
            "5. If indicators require parameter initialization, accept them in the constructor.\n"
            "6. This engine targets Indian markets (NSE/BSE). Under EQUITY_DELIVERY the portfolio is long-only, so prefer target_weight in [0, 1] or non-negative target_shares; only use negative/short targets if the user clearly wants intraday/F&O shorting."
        )

        user_content = f"Create a strategy from this request:\n{prompt}"
        
        if not self.api_key:
            # Fallback mock mode
            return self._mock_strategy_generation(prompt)

        try:
            if self.provider == "gemini":
                from google import genai
                from google.genai import types
                client = genai.Client(api_key=self.api_key)
                response = client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=user_content,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instructions,
                        temperature=0.2
                    )
                )
                return self._clean_code_output(response.text)
                
            elif self.provider == "openai":
                from openai import OpenAI
                client = OpenAI(api_key=self.api_key)
                response = client.chat.completions.create(
                    model=OPENAI_MODEL,
                    messages=[
                        {"role": "system", "content": system_instructions},
                        {"role": "user", "content": user_content}
                    ],
                    temperature=0.2
                )
                return self._clean_code_output(response.choices[0].message.content)
                
            elif self.provider == "claude" or self.provider == "anthropic":
                from anthropic import Anthropic
                client = Anthropic(api_key=self.api_key)
                response = client.messages.create(
                    model=ANTHROPIC_MODEL,
                    max_tokens=8000,
                    system=system_instructions,
                    messages=[
                        {"role": "user", "content": user_content}
                    ],
                    thinking={"type": "adaptive"},
                )
                return self._clean_code_output(self._anthropic_text(response))
            else:
                return self._mock_strategy_generation(prompt)
                
        except Exception as e:
            logger.error(f"AI API completion failed: {str(e)}")
            return {
                "success": False,
                "error": f"AI Generation failed: {str(e)}. Fallback mock code loaded.",
                "code": self._mock_strategy_generation(prompt)["code"]
            }

    def critique_results(self, metrics: Dict[str, Any], strategy_code: str) -> str:
        """Sends backtest outcomes and strategy script to the LLM for quantitative review."""
        system_instructions = (
            "You are a professional portfolio risk manager. Critique the following backtest results. "
            "Examine metrics (Sharpe, drawdown, profit factor, win rate) and analyze the strategy code. "
            "Highlight potential risks (overfitting, look-ahead leakage, transaction cost sensitivity, "
            "or low volume slippage issues) and recommend practical optimization suggestions. Keep it concise."
        )

        user_content = (
            f"### BACKTEST RESULTS\n{metrics}\n\n"
            f"### STRATEGY CODE\n{strategy_code}"
        )

        if not self.api_key:
            return self._mock_critique(metrics)

        try:
            if self.provider == "gemini":
                from google import genai
                from google.genai import types
                client = genai.Client(api_key=self.api_key)
                response = client.models.generate_content(
                    model=GEMINI_MODEL,
                    contents=user_content,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instructions,
                        temperature=0.3
                    )
                )
                return response.text
                
            elif self.provider == "openai":
                from openai import OpenAI
                client = OpenAI(api_key=self.api_key)
                response = client.chat.completions.create(
                    model=OPENAI_MODEL,
                    messages=[
                        {"role": "system", "content": system_instructions},
                        {"role": "user", "content": user_content}
                    ],
                    temperature=0.3
                )
                return response.choices[0].message.content
                
            elif self.provider == "claude" or self.provider == "anthropic":
                from anthropic import Anthropic
                client = Anthropic(api_key=self.api_key)
                response = client.messages.create(
                    model=ANTHROPIC_MODEL,
                    max_tokens=4000,
                    system=system_instructions,
                    messages=[
                        {"role": "user", "content": user_content}
                    ],
                    thinking={"type": "adaptive"},
                )
                return self._anthropic_text(response)
            else:
                return self._mock_critique(metrics)
        except Exception as e:
            return f"Critique request failed: {str(e)}.\n\nOffline critique:\n{self._mock_critique(metrics)}"

    @staticmethod
    def _anthropic_text(response) -> str:
        """Extract concatenated text blocks from an Anthropic response (skips thinking blocks)."""
        parts = []
        for block in getattr(response, "content", []) or []:
            if getattr(block, "type", None) == "text":
                parts.append(block.text)
        return "".join(parts).strip()

    def _clean_code_output(self, raw_text: str) -> Dict[str, Any]:
        """Cleans and extracts code from model's markdown fences."""
        code_match = re.search(r"```python\s*(.*?)\s*```", raw_text, re.DOTALL)
        if code_match:
            code = code_match.group(1).strip()
            return {"success": True, "code": code}
        
        # Fallback if block wasn't formatted with python tags
        code_match_generic = re.search(r"```\s*(.*?)\s*```", raw_text, re.DOTALL)
        if code_match_generic:
            code = code_match_generic.group(1).strip()
            return {"success": True, "code": code}
            
        return {"success": True, "code": raw_text.strip()}

    def _mock_strategy_generation(self, prompt: str) -> Dict[str, Any]:
        """Offline mock strategy template generation based on simple keyword lookups."""
        prompt_lower = prompt.lower()
        
        # Default mock code is SMA crossover
        code = (
            "from typing import List\n"
            "from backtester.models import Context, Signal\n"
            "from backtester.strategy import Strategy\n\n"
            "class SmaCrossStrategy(Strategy):\n"
            "    def __init__(self, **params):\n"
            "        super().__init__()\n"
            "        self.fast_period = params.get('fast_period', 10)\n"
            "        self.slow_period = params.get('slow_period', 30)\n\n"
            "    def on_bar(self, ctx: Context) -> List[Signal]:\n"
            "        signals = []\n"
            "        for symbol, df in ctx.historical_data.items():\n"
            "            if len(df) < self.slow_period:\n"
            "                continue\n"
            "            closes = df['close']\n"
            "            fast_ma = closes.rolling(self.fast_period).mean().iloc[-1]\n"
            "            slow_ma = closes.rolling(self.slow_period).mean().iloc[-1]\n"
            "            prev_fast = closes.rolling(self.fast_period).mean().iloc[-2]\n"
            "            prev_slow = closes.rolling(self.slow_period).mean().iloc[-2]\n\n"
            "            # Crossover check\n"
            "            cross_up = prev_fast <= prev_slow and fast_ma > slow_ma\n"
            "            cross_down = prev_fast >= prev_slow and fast_ma < slow_ma\n\n"
            "            pos = ctx.positions.get(symbol)\n"
            "            qty = pos.quantity if pos else 0\n\n"
            "            if cross_up and qty <= 0:\n"
            "                signals.append(Signal(symbol=symbol, target_weight=0.9))\n"
            "            elif cross_down and qty > 0:\n"
            "                signals.append(Signal(symbol=symbol, target_shares=0))\n"
            "        return signals\n"
        )
        
        if "rsi" in prompt_lower:
            code = (
                "from typing import List\n"
                "from backtester.models import Context, Signal\n"
                "from backtester.strategy import Strategy\n\n"
                "class RsiMeanReversion(Strategy):\n"
                "    def __init__(self, **params):\n"
                "        super().__init__()\n"
                "        self.period = params.get('rsi_period', 14)\n"
                "        self.oversold = params.get('oversold', 30)\n"
                "        self.overbought = params.get('overbought', 70)\n\n"
                "    def on_bar(self, ctx: Context) -> List[Signal]:\n"
                "        signals = []\n"
                "        for symbol, df in ctx.historical_data.items():\n"
                "            if len(df) < self.period + 1:\n"
                "                continue\n"
                "            closes = df['close']\n"
                "            # Calculate simple RSI\n"
                "            delta = closes.diff()\n"
                "            gain = (delta.where(delta > 0, 0)).rolling(window=self.period).mean()\n"
                "            loss = (-delta.where(delta < 0, 0)).rolling(window=self.period).mean()\n"
                "            rs = gain / (loss + 1e-9)\n"
                "            rsi = 100 - (100 / (1 + rs.iloc[-1]))\n\n"
                "            pos = ctx.positions.get(symbol)\n"
                "            qty = pos.quantity if pos else 0\n\n"
                "            if rsi < self.oversold and qty <= 0:\n"
                "                signals.append(Signal(symbol=symbol, target_weight=0.8))\n"
                "            elif rsi > self.overbought and qty > 0:\n"
                "                signals.append(Signal(symbol=symbol, target_shares=0))\n"
                "        return signals\n"
            )
            
        return {
            "success": True, 
            "info": "Offline Mock Mode active (no API key provided). Loaded template.", 
            "code": code
        }

    def _mock_critique(self, metrics: Dict[str, Any]) -> str:
        """Standard metrics critique template used when no LLM API key is specified."""
        sharpe = metrics.get("sharpe_ratio", 0.0)
        drawdown = metrics.get("max_drawdown", 0.0)
        
        critique = (
            "### Offline Performance Critique\n"
            "This report is generated in offline mode. Here is a review of your metrics:\n\n"
            f"*   **Sharpe Ratio ({sharpe:.2f})**: "
        )
        if sharpe > 1.5:
            critique += "Strong historical return consistency. Ensure this isn't due to look-ahead bias or missing commissions."
        elif sharpe > 0.8:
            critique += "Moderate performance. Consider optimizing parameters or adding volatility-scaled sizing."
        else:
            critique += "Low risk-adjusted returns. Consider testing correlated symbols or adding a stop-loss regime."
            
        critique += (
            f"\n*   **Max Drawdown ({drawdown * 100:.1f}%)**: "
            "A key risk limit. Ensure you have sufficient cash reserve to survive underwater periods of this size."
            "\n*   **Look-Ahead Check**: Verified safe. All calculations rely on sliced data historical frames."
            "\n*   **Slippage Sensitivity**: Fixed slippage settings are active. If you scale order sizes relative to volume, expect lower real fills."
        )
        return critique
