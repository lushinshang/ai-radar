"""公開的挑選規則（關鍵字）。只用來決定「列不列」。"""
import re
import urllib.parse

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

# 天文新聞中的 Gemini（雙子座）等字詞可能撞到產品名稱。
OFFTOPIC = re.compile(r"太陽黑子|太阳黑子|日冕物質拋射|日冕物质抛射|太陽閃焰|太阳耀斑|磁能(?:噴發|爆發|释放|釋放)|sunspots?|solar flares?", re.I)
EXPLICIT_AI = re.compile(r"人工智慧|人工智能|機器學習|机器学习|語言模型|语言模型|(?<![A-Za-z])(?:AI|AGI|LLM|GPT)(?![A-Za-z])|artificial intelligence|machine learning", re.I)


def relevant(title):
    return not OFFTOPIC.search(title) or bool(EXPLICIT_AI.search(title))


def clean_url(url):
    """只移除追蹤參數，保留其餘查詢字串的原始編碼與順序。"""
    parts = urllib.parse.urlsplit(url)
    query = "&".join(p for p in parts.query.split("&")
                     if p and not urllib.parse.unquote_plus(p.split("=", 1)[0]).lower().startswith("utm_"))
    return urllib.parse.urlunsplit(parts._replace(query=query))

# 首頁標籤：只看標題用字，不研判內容。(代號, 顯示名稱, 規則)
TAGS = tuple((k, n, re.compile(p, re.I)) for k, n, p in (
    ("model", "模型", r"模型|\bmodels?\b|GPT|Claude|Gemini|Llama|Qwen|DeepSeek|Mistral|\bLLM\b|\bMoE\b|fine-tun(?:e|ed|ing)|微調|Grok|ChatGPT|Sora|Midjourney|multimodal|多模態|diffusion"),
    ("agent", "Agent", r"agent|代理|智慧體|(?<![A-Za-z])MCP(?![A-Za-z])|Claude Code|Codex|Copilot|Vibe Coding|\bskills\b|\bswarm\b|AI 助理|\bbot\b"),
    ("security", "資安與安全", r"資安|安全|駭|漏洞|詐騙|深偽|deepfake|security|safety|attack|vulnerab|jailbreak|prompt injection|malware|phishing|SynthID|\brisk\b|風險|限制存取|protective"),
    ("chip", "晶片與算力", r"晶片|半導體|算力|輝達|NVIDIA|GPU|\bchips?\b|資料中心|data cent|\bHBM\b|\bTPU\b|datacenter|運算中心|AI 基建|供電|power grid|\bMLCC\b"),
    ("policy", "政策法規", r"法規|法案|法院|監管|政策|訴訟|禁令|管制|白宮|歐盟|regulat|\blaws?\b|policy|court|lawsuit|\bban(s|ned)?\b|Congress|國會|版權|盜版|copyright|求償|\btrial\b|\bv\. "),
    ("open", "開源", r"開源|open[- ]source|open[- ]weight|GitHub|Hugging ?Face"),
    ("research", "研究", r"研究|論文|\bpapers?\b|research|benchmark|arXiv"),
    ("dev", "開發與工具", r"Vibe Coding|Codex|Claude Code|\bskills\b|\bSDK\b|\bAPI\b|SageMaker|Bedrock|Plugin|software factor|GitHub"),
    ("media", "影音生成", r"\bvideo\b|\baudio\b|\bvoice\b|diffusion|\b3D\b|影片|語音|transcription|image editing|Nano banana"),
    ("org", "官方大廠", r"OpenAI|Anthropic|Google|DeepMind|\bMeta\b|Microsoft|\bAWS\b|Amazon|NVIDIA|輝達|\bxAI\b|Hugging ?Face|Apple|蘋果"),
    ("kol", "KOL 與人物", r"Karpathy|Simon Willison|Sam Altman|Dario Amodei|黃仁勳|Jensen Huang|吳恩達|Andrew Ng|Yann LeCun|Demis Hassabis|馬斯克|Musk|唐鳳|audreyt|ihower|李宏毅|陳縕儂|Ethan Mollick|Gary Marcus|Nathan Lambert|Sebastian Raschka|poteto|thsottiaux|mattpocockuk"),
))

# 公開資料不得出現的字串
LEAK = re.compile(r"/Users/|/home/runner|protonmail|@gmail\.com")
