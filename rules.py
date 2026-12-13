"""公開的挑選規則（關鍵字）。只用來決定「列不列」。"""
import re

# AI 主題（列不列、標哪個主題的依據；不研判內容）。AI 兩字前後不能是英文字母，避免 Gmail、said 之類誤判
_AI_EN = ["ChatGPT", "OpenAI", "Anthropic", "Claude", "Gemini", "Copilot", "DeepSeek", "Grok", "Llama",
          "Mistral", "Qwen", "Perplexity", "Midjourney", "Sora", "Stable Diffusion", "agentic", "prompt injection",
          "jailbreak", "fine-tun(?:e|ed|ing)", "NVIDIA", "Deepfakes?", "generative", "machine learning", "artificial intelligence",
          "neural networks?", "large language models?"]
AI = re.compile(
    r"人工智慧|生成式|大型語言模型|大模型|語言模型|多模態|神經網路|機器學習|深度學習|深偽|AI 代理|代理式|提示詞|越獄|微調|輝達|算力|"
    r"(?<![A-Za-z])(?:(?-i:AI|AGI|GPT|LLM|RAG|MCP)|" + "|".join(_AI_EN) + r")s?(?![A-Za-z])", re.I)  # 縮寫要全大寫，避免 Ai Weiwei、rag doll

ADULT = re.compile(r"(?<![A-Za-z])(?:nsfw|porn\w*|hentai|xxx|adult[\s_-]+content|nude|nudify\w*|undress\w*)(?![A-Za-z])|色情|成人內容|成人内容", re.I)

# 中央社：拿掉這些詞之後仍命中 AI 才收
CHIP = re.compile(r"輝達|算力|NVIDIA", re.I)

# 首頁標籤：只看標題用字，不研判內容。(代號, 顯示名稱, 規則)
TAGS = tuple((k, n, re.compile(p, re.I)) for k, n, p in (
    ("model", "模型", r"模型|\bmodels?\b|GPT|Claude|Gemini|Llama|Qwen|DeepSeek|Mistral"),
    ("agent", "Agent", r"agent|代理|智慧體|(?<![A-Za-z])MCP(?![A-Za-z])"),
    ("security", "資安與安全", r"資安|安全|駭|漏洞|詐騙|深偽|deepfake|security|safety|attack|vulnerab|jailbreak|prompt injection|malware|phishing"),
    ("chip", "晶片與算力", r"晶片|半導體|算力|輝達|NVIDIA|GPU|\bchips?\b|資料中心|data cent"),
    ("policy", "政策法規", r"法規|法案|法院|監管|政策|訴訟|禁令|管制|白宮|歐盟|regulat|\blaws?\b|policy|court|lawsuit|\bban(s|ned)?\b"),
    ("open", "開源", r"開源|open[- ]source|open[- ]weight|GitHub|Hugging ?Face"),
    ("research", "研究", r"研究|論文|\bpapers?\b|research|benchmark|arXiv"),
))

# 公開資料不得出現的字串
LEAK = re.compile(r"/Users/|/home/runner|protonmail|@gmail\.com")
