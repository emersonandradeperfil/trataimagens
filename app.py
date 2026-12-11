import io
import json
import os
import re
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk
import unicodedata

from dotenv import load_dotenv
from google import genai
from google.genai import types
from PIL import Image, ImageOps

load_dotenv()

EXTENSOES_SUPORTADAS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

AMBIENTES_PADRAO = [
    "Fachada",
    "Sala",
    "Quarto",
    "Cozinha",
    "Banheiro",
    "Condominio",
    "Varanda",
    "Area Externa",
    "Lavanderia",
    "Escritorio",
    "Outros",
]

PROMPT_SISTEMA = """
Você é um assistente especializado em fotografia imobiliária.
Analise a imagem enviada e identifique qual é o cômodo ou espaço principal mostrado.

Retorne APENAS um objeto JSON válido, sem markdown, com exatamente estas duas chaves:
{
  "comodo": "Nome do cômodo em Português (ex: Fachada, Sala, Quarto, Cozinha, Banheiro, Condominio, Varanda, Area Externa, Lavanderia, Escritorio, Outros)",
  "nome_arquivo": "descricao-curta-em-minusculas-sem-acento-separada-por-hifen"
}

Regras:
- Se for a parte externa do próprio imóvel/casa/prédio ou entrada principal da unidade, use "Fachada" ou "Area Externa".
- Se for piscina, academia, salão de festas, churrasqueira coletiva ou áreas comuns do prédio/residencial, use "Condominio".
- Se for cômodo interno comum, use exatamente "Sala", "Quarto", "Cozinha" ou "Banheiro" quando couber.
- Se for outro espaço claro, use um nome curto e limpo (ex: "Varanda", "Lavanderia", "Escritorio", "Closet", "Lavabo").
- Em "nome_arquivo", use apenas letras minúsculas, números e hífens (sem extensão).
"""

PROMPT_FICHA_IMOVEL = """
Você é um assistente especializado em cadastro imobiliário para o portal Teca Borges (São Paulo/SP).
Sua tarefa é ler uma ficha técnica desorganizada (em texto, imagem ou ambos) e converter para um JSON rigorosamente padronizado para importação no banco de dados.

Retorne APENAS um objeto JSON válido, sem markdown, seguindo EXATAMENTE esta estrutura e tipos de dados:
{
  "titulo": "Título comercial atraente e objetivo (ex: Apartamento de 48m² com 2 Quartos e Varanda para Locação no Itaim Bibi)",
  "condominio_nome": "Nome do edifício/condomínio ou string vazia se não informado",
  "descricao": "Texto comercial bem redigido, fluido e organizado em parágrafos (use \n\n para separar parágrafos), descrevendo metragem, localização (rua/bairro), cômodos, acabamentos, áreas comuns do condomínio e valores (venda/locação, condomínio e IPTU).",
  "tipo": "apartamento",
  "destaque": true,
  "precos": {
    "venda": 0,
    "locacao": 0,
    "condominio": 0,
    "iptu": 0
  },
  "caracteristicas": {
    "util": 0,
    "total": 0,
    "quartos": 0,
    "suites": 0,
    "banheiros": 0,
    "vagas": 0,
    "itens": {
      "facilidades": [],
      "diferenciais": [],
      "area_externa": [],
      "comodos": []
    }
  },
  "endereco": {
    "cep": "",
    "numero": "",
    "complemento": ""
  }
}

Regras obrigatórias de padronização:
1. "tipo": normalize sempre em minúsculas sem acento para uma destas opções: "apartamento", "casa", "sobrado", "cobertura", "studio", "kitnet", "flat", "sala_comercial", "conjunto_comercial", "loja", "galpao", "terreno", "outro".
2. "destaque": defina sempre como true (o usuário desmarca manualmente depois se não for destaque).
3. "precos": use apenas números (int ou float, sem "R$" ou pontos de milhar; use ponto para centavos, ex: 181.66). Se o imóvel for só para locação, deixe "venda": 0. Se for só para venda, deixe "locacao": 0. Se não informado, use 0.
4. "caracteristicas":
   - Use números inteiros ou decimais (0 se não informado). Se só houver uma metragem informada, repita o mesmo valor em "util" e "total".
   - Se houver suítes mas não ficar claro se estão incluídas no total de quartos, considere que suíte conta como quarto (ex: "2 dorms sendo 1 suíte" -> quartos: 2, suites: 1).
   - "itens": categorize as características mencionadas em listas de strings curtas em Português com inicial maiúscula, ordenadas alfabeticamente e sem duplicatas:
     * "facilidades": itens do prédio/segurança/infraestrutura (ex: "Academia", "Ar-condicionado", "Elevador", "Gerador", "Lavanderia coletiva", "Permite animais", "Portaria 24h", "Vaga demarcada", "Vaga indeterminada").
     * "diferenciais": acabamentos e detalhes internos (ex: "Armários embutidos", "Box de vidro", "Cozinha americana", "De frente para a rua", "Mobiliado", "Piso de madeira", "Piso laminado", "Piso porcelanato", "Reformado", "Vista livre").
     * "area_externa": lazer e áreas externas comuns ou privativas (ex: "Brinquedoteca", "Churrasqueira", "Espaço gourmet", "Jardim", "Piscina", "Playground", "Quadra poliesportiva", "Quintal", "Salão de festas", "Salão de jogos", "Sauna").
     * "comodos": dependências do imóvel (ex: "Área de serviço", "Closet", "Copa", "Cozinha", "Dependência de empregada", "Despensa", "Escritório", "Lavabo", "Sala de estar", "Sala de jantar", "Sala para 2 ambientes", "Varanda / Terraço").
5. "endereco":
   - "cep": formate como "00000-000" se encontrar o CEP na ficha/imagem; caso contrário, deixe "".
   - "numero": apenas o número do endereço como string (ex: "206"), ou "" se não informado.
   - "complemento": unidade/bloco/torre (ex: "apto 131", "Bloco B - apto 42"), ou "" se não informado.
   - Rua, bairro e cidade não têm campo próprio no objeto endereco, então inclua-os naturalmente no início da "descricao" e no "titulo".
6. Nunca invente valores numéricos, CEP ou endereço que não estejam na ficha. Quando faltar informação, use 0 para números, "" para strings e [] para listas.
"""

TIPOS_VALIDOS = {
    "apartamento",
    "casa",
    "sobrado",
    "cobertura",
    "studio",
    "kitnet",
    "flat",
    "sala_comercial",
    "conjunto_comercial",
    "loja",
    "galpao",
    "terreno",
    "outro",
}


def calcular_saida_padrao(pasta_origem: str, nome_pasta_saida: str = "tratadas") -> str:
    origem_limpa = os.path.abspath(pasta_origem)
    pasta_pai = os.path.dirname(origem_limpa)
    base_saida = pasta_pai if pasta_pai and pasta_pai != origem_limpa else origem_limpa
    return os.path.join(base_saida, nome_pasta_saida)


def limpar_nome_pasta(nome: str) -> str:
    texto = (nome or "Outros").strip()
    if not texto:
        return "Outros"
    texto = re.sub(r'[\\/:*?"<>|]+', "", texto)
    texto = re.sub(r"\s+", " ", texto).strip()
    return texto.title() if texto.islower() else texto


def limpar_slug_arquivo(texto: str, fallback: str = "foto") -> str:
    norm = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    sem_acento = "".join(c for c in norm if not unicodedata.combining(c))
    slug = re.sub(r"[^a-z0-9]+", "-", sem_acento).strip("-")
    return slug[:50] or fallback


def carregar_imagem_corrigida(caminho_imagem: str) -> Image.Image:
    with Image.open(caminho_imagem) as img:
        img_corrigida = ImageOps.exif_transpose(img)
        if img_corrigida.mode in ("RGBA", "LA"):
            fundo = Image.new("RGB", img_corrigida.size, (255, 255, 255))
            alpha = img_corrigida.split()[-1]
            fundo.paste(img_corrigida.convert("RGB"), mask=alpha)
            return fundo
        if img_corrigida.mode != "RGB":
            return img_corrigida.convert("RGB")
        return img_corrigida.copy()


def redimensionar_imagem(img: Image.Image, largura_maxima: int) -> Image.Image:
    if largura_maxima <= 0:
        return img
    largura, altura = img.size
    if largura <= largura_maxima:
        return img
    proporcao = largura_maxima / float(largura)
    nova_altura = max(1, int(round(altura * proporcao)))
    return img.resize((largura_maxima, nova_altura), Image.Resampling.LANCZOS)


def gerar_miniatura_bytes(img: Image.Image, max_lado: int = 640, qualidade: int = 72) -> bytes:
    thumb = img.copy()
    thumb.thumbnail((max_lado, max_lado), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    thumb.save(buffer, format="WEBP", quality=qualidade, method=4)
    return buffer.getvalue()


def _converter_numero(valor, inteiro: bool = False):
    if valor is None or isinstance(valor, bool):
        return 0
    if isinstance(valor, (int, float)):
        num = float(valor)
    else:
        texto = str(valor).strip()
        texto = re.sub(r"[^0-9,.-]", "", texto)
        if not texto:
            return 0
        if "," in texto and "." in texto:
            if texto.rfind(",") > texto.rfind("."):
                texto = texto.replace(".", "").replace(",", ".")
            else:
                texto = texto.replace(",", "")
        elif "," in texto:
            texto = texto.replace(",", ".")
        try:
            num = float(texto)
        except ValueError:
            return 0

    if num < 0:
        num = 0
    if inteiro or num.is_integer():
        return int(round(num))
    return round(num, 2)


def _limpar_lista_strings(lista) -> list[str]:
    if not isinstance(lista, list):
        return []
    vistos = set()
    resultado = []
    for item in lista:
        txt = str(item or "").strip()
        if txt and txt.lower() not in vistos:
            vistos.add(txt.lower())
            resultado.append(txt)
    return resultado


def normalizar_json_imovel(payload: dict, destaque_padrao: bool = True) -> dict:
    if not isinstance(payload, dict):
        payload = {}

    tipo_bruto = limpar_slug_arquivo(str(payload.get("tipo", "apartamento")), fallback="apartamento").replace("-", "_")
    tipo_final = tipo_bruto if tipo_bruto in TIPOS_VALIDOS else "apartamento"

    precos_raw = payload.get("precos") if isinstance(payload.get("precos"), dict) else {}
    caract_raw = payload.get("caracteristicas") if isinstance(payload.get("caracteristicas"), dict) else {}
    itens_raw = caract_raw.get("itens") if isinstance(caract_raw.get("itens"), dict) else {}
    end_raw = payload.get("endereco") if isinstance(payload.get("endereco"), dict) else {}

    util = _converter_numero(caract_raw.get("util"), inteiro=False)
    total = _converter_numero(caract_raw.get("total"), inteiro=False)
    if util > 0 and total == 0:
        total = util
    elif total > 0 and util == 0:
        util = total

    cep_digits = re.sub(r"\D", "", str(end_raw.get("cep") or ""))
    cep_formatado = f"{cep_digits[:5]}-{cep_digits[5:8]}" if len(cep_digits) == 8 else str(end_raw.get("cep") or "").strip()

    return {
        "titulo": str(payload.get("titulo") or "").strip(),
        "condominio_nome": str(payload.get("condominio_nome") or "").strip(),
        "descricao": str(payload.get("descricao") or "").strip(),
        "tipo": tipo_final,
        "destaque": bool(destaque_padrao),
        "precos": {
            "venda": _converter_numero(precos_raw.get("venda"), inteiro=False),
            "locacao": _converter_numero(precos_raw.get("locacao"), inteiro=False),
            "condominio": _converter_numero(precos_raw.get("condominio"), inteiro=False),
            "iptu": _converter_numero(precos_raw.get("iptu"), inteiro=False),
        },
        "caracteristicas": {
            "util": util,
            "total": total,
            "quartos": _converter_numero(caract_raw.get("quartos"), inteiro=True),
            "suites": _converter_numero(caract_raw.get("suites"), inteiro=True),
            "banheiros": _converter_numero(caract_raw.get("banheiros"), inteiro=True),
            "vagas": _converter_numero(caract_raw.get("vagas"), inteiro=True),
            "itens": {
                "facilidades": _limpar_lista_strings(itens_raw.get("facilidades")),
                "diferenciais": _limpar_lista_strings(itens_raw.get("diferenciais")),
                "area_externa": _limpar_lista_strings(itens_raw.get("area_externa")),
                "comodos": _limpar_lista_strings(itens_raw.get("comodos")),
            },
        },
        "endereco": {
            "cep": cep_formatado,
            "numero": str(end_raw.get("numero") or "").strip(),
            "complemento": str(end_raw.get("complemento") or "").strip(),
        },
    }


def classificar_com_gemini(client: genai.Client, modelo: str, img_rgb: Image.Image, nome_original: str) -> dict:
    thumb_bytes = gerar_miniatura_bytes(img_rgb, max_lado=640, qualidade=72)
    fallback_slug = limpar_slug_arquivo(os.path.splitext(nome_original)[0], fallback="foto")

    try:
        resposta = client.models.generate_content(
            model=modelo,
            contents=[
                types.Part.from_bytes(data=thumb_bytes, mime_type="image/webp"),
                "Classifique o ambiente desta foto imobiliária.",
            ],
            config=types.GenerateContentConfig(
                system_instruction=PROMPT_SISTEMA,
                temperature=0.1,
                response_mime_type="application/json",
            ),
        )
        texto_resp = (resposta.text or "").strip()
        match = re.search(r"\{.*\}", texto_resp, re.DOTALL)
        payload = json.loads(match.group(0) if match else texto_resp)

        comodo = limpar_nome_pasta(str(payload.get("comodo", "Outros")))
        slug = limpar_slug_arquivo(str(payload.get("nome_arquivo", fallback_slug)), fallback=fallback_slug)
        return {"comodo": comodo, "nome_arquivo": slug}
    except Exception as exc:
        return {
            "comodo": "Outros",
            "nome_arquivo": fallback_slug,
            "erro": str(exc),
        }


def extrair_ficha_com_gemini(
    client: genai.Client,
    modelo: str,
    texto_ficha: str,
    caminhos_imagens: list[str],
    destaque_padrao: bool = True,
) -> dict:
    conteudos = []

    for caminho in caminhos_imagens:
        img_rgb = carregar_imagem_corrigida(caminho)
        # Mantém até 1400px para preservar leitura nítida de prints e fichas escaneadas sem gastar tokens à toa
        img_bytes = gerar_miniatura_bytes(img_rgb, max_lado=1400, qualidade=84)
        conteudos.append(types.Part.from_bytes(data=img_bytes, mime_type="image/webp"))

    texto_limpo = (texto_ficha or "").strip()
    if texto_limpo:
        conteudos.append(f"Ficha técnica / anotações do imóvel:\n\n{texto_limpo}")
    else:
        conteudos.append("Extraia todos os dados da ficha técnica do imóvel presentes nas imagens enviadas.")

    resposta = client.models.generate_content(
        model=modelo,
        contents=conteudos,
        config=types.GenerateContentConfig(
            system_instruction=PROMPT_FICHA_IMOVEL,
            temperature=0.1,
            response_mime_type="application/json",
        ),
    )

    texto_resp = (resposta.text or "").strip()
    match = re.search(r"\{.*\}", texto_resp, re.DOTALL)
    payload = json.loads(match.group(0) if match else texto_resp)
    return normalizar_json_imovel(payload, destaque_padrao=destaque_padrao)


def salvar_webp(img: Image.Image, destino_sem_ext: str, qualidade: int) -> str:
    os.makedirs(os.path.dirname(destino_sem_ext), exist_ok=True)
    caminho_final = f"{destino_sem_ext}.webp"
    contador = 2
    while os.path.exists(caminho_final):
        caminho_final = f"{destino_sem_ext}-{contador}.webp"
        contador += 1

    img.save(
        caminho_final,
        format="WEBP",
        quality=qualidade,
        method=6,
        optimize=True,
    )
    return caminho_final


def listar_imagens(pasta_origem: str, pasta_saida: str) -> list[str]:
    arquivos = []
    saida_abs = os.path.abspath(pasta_saida)
    for raiz, dirs, nomes in os.walk(pasta_origem):
        dirs[:] = [d for d in dirs if os.path.abspath(os.path.join(raiz, d)) != saida_abs and not d.startswith(".")]
        for nome in sorted(nomes):
            ext = os.path.splitext(nome)[1].lower()
            if ext in EXTENSOES_SUPORTADAS:
                arquivos.append(os.path.join(raiz, nome))
    return arquivos


class OrganizadorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Cadastra Imóveis")
        self.root.geometry("820x660")
        self.root.minsize(720, 580)

        self.processando = False
        self.gerando_json = False
        self._ultima_saida_sugerida = ""
        self.imagens_ficha: list[str] = []

        self.var_modelo = tk.StringVar(value=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
        self.var_destaque = tk.BooleanVar(value=True)

        self._montar_ui()

    def _montar_ui(self):
        pad = {"padx": 12, "pady": 6}

        # Barra superior compartilhada (Modelo Gemini)
        frame_modelo = ttk.Frame(self.root, padding=(12, 8, 12, 2))
        frame_modelo.pack(fill="x")
        ttk.Label(frame_modelo, text="Modelo Gemini:").pack(side="left")
        ttk.Entry(frame_modelo, textvariable=self.var_modelo, width=26).pack(side="left", padx=(6, 12))
        ttk.Label(
            frame_modelo,
            text="",
            foreground="#64748b",
        ).pack(side="left")

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill="both", expand=True, padx=12, pady=(4, 12))

        self.aba_imagens = ttk.Frame(self.notebook)
        self.aba_ficha = ttk.Frame(self.notebook)

        self.notebook.add(self.aba_imagens, text="Tratar imagens")
        self.notebook.add(self.aba_ficha, text="Ficha Técnica")

        self._montar_aba_imagens(pad)
        self._montar_aba_ficha(pad)

    def _montar_aba_imagens(self, pad: dict):
        frame_topo = ttk.LabelFrame(self.aba_imagens, text="Pastas", padding=10)
        frame_topo.pack(fill="x", **pad)

        ttk.Label(frame_topo, text="Carregar:").grid(row=0, column=0, sticky="w", pady=3)
        self.var_origem = tk.StringVar()
        ttk.Entry(frame_topo, textvariable=self.var_origem).grid(row=0, column=1, sticky="ew", padx=6, pady=3)
        ttk.Button(frame_topo, text="Escolher...", command=self._escolher_origem).grid(row=0, column=2, pady=3)

        ttk.Label(frame_topo, text="Salvar:").grid(row=1, column=0, sticky="w", pady=3)
        self.var_saida = tk.StringVar()
        ttk.Entry(frame_topo, textvariable=self.var_saida).grid(row=1, column=1, sticky="ew", padx=6, pady=3)
        ttk.Button(frame_topo, text="Escolher...", command=self._escolher_saida).grid(row=1, column=2, pady=3)
        frame_topo.columnconfigure(1, weight=1)

        frame_cfg = ttk.LabelFrame(self.aba_imagens, text="Compressão WebP", padding=10)
        frame_cfg.pack(fill="x", **pad)

        ttk.Label(frame_cfg, text="Largura máx. (px):").grid(row=0, column=0, sticky="w")
        self.var_largura = tk.StringVar(value="1600")
        ttk.Entry(frame_cfg, textvariable=self.var_largura, width=10).grid(row=0, column=1, sticky="w", padx=(4, 18))

        ttk.Label(frame_cfg, text="Qualidade WebP (1-100):").grid(row=0, column=2, sticky="w")
        self.var_qualidade = tk.StringVar(value="82")
        ttk.Entry(frame_cfg, textvariable=self.var_qualidade, width=8).grid(row=0, column=3, sticky="w", padx=(4, 16))

        frame_acoes = ttk.Frame(self.aba_imagens, padding=(12, 2, 12, 2))
        frame_acoes.pack(fill="x")

        self.btn_iniciar = ttk.Button(frame_acoes, text="Iniciar Tratamento e Organização", command=self._iniciar)
        self.btn_iniciar.pack(side="left")

        self.btn_limpar = ttk.Button(frame_acoes, text="Limpar log", command=self._limpar_log)
        self.btn_limpar.pack(side="left", padx=(8, 0))

        self.lbl_status = ttk.Label(frame_acoes, text="")
        self.lbl_status.pack(side="left", padx=12)

        self.barra = ttk.Progressbar(self.aba_imagens, mode="determinate")
        self.barra.pack(fill="x", padx=12, pady=(6, 4))

        frame_log = ttk.LabelFrame(self.aba_imagens, text="Log de execução", padding=8)
        frame_log.pack(fill="both", expand=True, **pad)

        self.txt_log = scrolledtext.ScrolledText(frame_log, height=14, state="disabled", font=("Consolas", 9))
        self.txt_log.pack(fill="both", expand=True)

    def _montar_aba_ficha(self, pad: dict):
        # Entrada: Texto bagunçado + Imagens da ficha
        frame_entrada = ttk.LabelFrame(
            self.aba_ficha,
            text="Cole o texto da ficha técnica",
            padding=8,
        )
        frame_entrada.pack(fill="both", expand=True, **pad)

        self.txt_ficha_entrada = scrolledtext.ScrolledText(frame_entrada, height=8, font=("Consolas", 9))
        self.txt_ficha_entrada.pack(fill="both", expand=True)

        frame_anexos = ttk.Frame(frame_entrada)
        frame_anexos.pack(fill="x", pady=(6, 0))

        ttk.Button(
            frame_anexos,
            text="Adicionar imagens",
            command=self._anexar_imagens_ficha,
        ).pack(side="left")

        ttk.Button(
            frame_anexos,
            text="Remover imagens",
            command=self._limpar_imagens_ficha,
        ).pack(side="left", padx=(6, 10))

        self.lbl_anexos_ficha = ttk.Label(frame_anexos, text="Nenhuma imagem anexada", foreground="#64748b")
        self.lbl_anexos_ficha.pack(side="left")

        # Barra de ações do JSON
        frame_acoes_json = ttk.Frame(self.aba_ficha, padding=(12, 2, 12, 2))
        frame_acoes_json.pack(fill="x")

        self.btn_gerar_json = ttk.Button(
            frame_acoes_json,
            text="Gerar JSON",
            command=self._iniciar_geracao_json,
        )
        self.btn_gerar_json.pack(side="left")

        ttk.Checkbutton(
            frame_acoes_json,
            text='Destacar imóvel',
            variable=self.var_destaque,
        ).pack(side="left", padx=(12, 8))

        ttk.Button(
                    frame_acoes_json,
                    text="Limpar",
                    command=self._limpar_ficha,
                ).pack(side="right")

        ttk.Button(
            frame_acoes_json,
            text="Salvar JSON",
            command=self._salvar_arquivo_json,
        ).pack(side="right", padx=(0, 6))

        ttk.Button(
                    frame_acoes_json,
                    text="Copiar JSON",
                    command=self._copiar_json,
                ).pack(side="right", padx=(0, 6))        

        self.lbl_status_json = ttk.Label(frame_acoes_json, text="")
        self.lbl_status_json.pack(side="left", padx=8)

        # Saída: JSON pronto para cadastro
        frame_saida = ttk.LabelFrame(
            self.aba_ficha,
            text="JSON Gerado",
            padding=8,
        )
        frame_saida.pack(fill="both", expand=True, **pad)

        self.txt_json_saida = scrolledtext.ScrolledText(frame_saida, height=13, font=("Consolas", 9))
        self.txt_json_saida.pack(fill="both", expand=True)

    def _log(self, msg: str):
        def _append():
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", msg + "\n")
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")

        self.root.after(0, _append)

    def _limpar_log(self):
        if self.processando:
            return
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")
        self.barra.configure(value=0)
        self.lbl_status.configure(text="Pronto.")

    def _escolher_origem(self):
        pasta = filedialog.askdirectory(title="Selecione a pasta com as fotos do imóvel")
        if pasta:
            self.var_origem.set(pasta)
            sugerida = calcular_saida_padrao(pasta, "tratadas")
            saida_atual = self.var_saida.get().strip()
            if not saida_atual or saida_atual == self._ultima_saida_sugerida:
                self.var_saida.set(sugerida)
            self._ultima_saida_sugerida = sugerida

    def _escolher_saida(self):
        inicial = self.var_saida.get().strip() or os.path.dirname(self.var_origem.get().strip() or os.getcwd())
        pasta = filedialog.askdirectory(initialdir=inicial, title="Selecione onde salvar as pastas por cômodo")
        if pasta:
            self.var_saida.set(pasta)

    def _iniciar(self):
        if self.processando:
            return

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            messagebox.showerror("Chave ausente", "Configure GEMINI_API_KEY no seu arquivo .env.")
            return

        pasta_origem = self.var_origem.get().strip()
        if not pasta_origem or not os.path.isdir(pasta_origem):
            messagebox.showwarning("Pasta inválida", "Selecione uma pasta de origem válida.")
            return

        pasta_saida = self.var_saida.get().strip() or calcular_saida_padrao(pasta_origem, "tratadas")

        try:
            largura_max = int(self.var_largura.get().strip() or "1600")
            qualidade = int(self.var_qualidade.get().strip() or "82")
            if not (1 <= qualidade <= 100):
                raise ValueError("Qualidade fora do intervalo 1..100")
            if largura_max < 0:
                raise ValueError("Largura não pode ser negativa")
        except ValueError:
            messagebox.showerror("Parâmetros inválidos", "Verifique largura máxima e qualidade WebP (1 a 100).")
            return

        modelo = self.var_modelo.get().strip() or "gemini-3.5-flash-lite"

        self.processando = True
        self.btn_iniciar.configure(state="disabled")
        self.btn_limpar.configure(state="disabled")
        self.txt_log.configure(state="normal")
        self.txt_log.delete("1.0", "end")
        self.txt_log.configure(state="disabled")

        threading.Thread(
            target=self._executar_lote,
            args=(api_key, pasta_origem, pasta_saida, largura_max, qualidade, modelo),
            daemon=True,
        ).start()

    def _executar_lote(
        self,
        api_key: str,
        pasta_origem: str,
        pasta_saida: str,
        largura_max: int,
        qualidade: int,
        modelo: str,
    ):
        try:
            arquivos = listar_imagens(pasta_origem, pasta_saida)
            total = len(arquivos)
            if total == 0:
                self._log("Nenhuma imagem suportada encontrada na pasta selecionada.")
                return

            self.root.after(0, lambda: self.barra.configure(maximum=total, value=0))
            self._log(f"Encontradas {total} imagens. Iniciando tratamento e classificação ({modelo})...")

            client = genai.Client(api_key=api_key)
            os.makedirs(pasta_saida, exist_ok=True)

            for idx, caminho in enumerate(arquivos, start=1):
                nome_base = os.path.basename(caminho)
                peso_antes_kb = os.path.getsize(caminho) / 1024.0

                try:
                    img_rgb = carregar_imagem_corrigida(caminho)
                    img_tratada = redimensionar_imagem(img_rgb, largura_max)

                    info = classificar_com_gemini(client, modelo, img_tratada, nome_base)
                    comodo = info["comodo"]
                    slug = info["nome_arquivo"]

                    pasta_comodo = os.path.join(pasta_saida, comodo)
                    destino_sem_ext = os.path.join(pasta_comodo, slug)
                    caminho_salvo = salvar_webp(img_tratada, destino_sem_ext, qualidade)

                    peso_depois_kb = os.path.getsize(caminho_salvo) / 1024.0
                    msg = (
                        f"[{idx}/{total}] {nome_base} -> {comodo}/{os.path.basename(caminho_salvo)} "
                        f"({peso_antes_kb:.0f} KB -> {peso_depois_kb:.0f} KB)"
                    )
                    if "erro" in info:
                        msg += f" [aviso Gemini: {info['erro']}]"
                    self._log(msg)
                except Exception as exc:
                    self._log(f"[{idx}/{total}] ERRO em {nome_base}: {exc}")

                self.root.after(0, lambda v=idx: self.barra.configure(value=v))
                self.root.after(0, lambda v=idx, t=total: self.lbl_status.configure(text=f"Processando {v}/{t}..."))

            self._log(f"\nConcluído! Arquivos salvos em: {pasta_saida}")
            self.root.after(0, lambda: messagebox.showinfo("Concluído", f"Imagens organizadas em:\n{pasta_saida}"))
        finally:
            self.processando = False
            self.root.after(0, lambda: self.btn_iniciar.configure(state="normal"))
            self.root.after(0, lambda: self.btn_limpar.configure(state="normal"))
            self.root.after(0, lambda: self.lbl_status.configure(text="Concluído"))

    # --- Métodos da Aba 2: Ficha Técnica -> JSON ---

    def _anexar_imagens_ficha(self):
        caminhos = filedialog.askopenfilenames(
            title="Selecione print(s) ou foto(s) da ficha técnica",
            filetypes=[
                ("Imagens", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff"),
                ("Todos os arquivos", "*.*"),
            ],
        )
        if not caminhos:
            return
        for c in caminhos:
            if c not in self.imagens_ficha:
                self.imagens_ficha.append(c)
        self._atualizar_label_anexos()

    def _limpar_imagens_ficha(self):
        self.imagens_ficha.clear()
        self._atualizar_label_anexos()

    def _atualizar_label_anexos(self):
        qtd = len(self.imagens_ficha)
        if qtd == 0:
            self.lbl_anexos_ficha.configure(text="Nenhuma imagem anexada.", foreground="#64748b")
        elif qtd == 1:
            nome = os.path.basename(self.imagens_ficha[0])
            self.lbl_anexos_ficha.configure(text=f"1 imagem anexada: {nome}", foreground="#0f172a")
        else:
            nomes = ", ".join(os.path.basename(c) for c in self.imagens_ficha[:3])
            extra = f" (+{qtd - 3})" if qtd > 3 else ""
            self.lbl_anexos_ficha.configure(text=f"{qtd} imagens anexadas: {nomes}{extra}", foreground="#0f172a")

    def _limpar_ficha(self):
        if self.gerando_json:
            return
        self.txt_ficha_entrada.delete("1.0", "end")
        self.txt_json_saida.delete("1.0", "end")
        self._limpar_imagens_ficha()
        self.lbl_status_json.configure(text="")

    def _iniciar_geracao_json(self):
        if self.gerando_json:
            return

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key:
            messagebox.showerror("Chave ausente", "Configure GEMINI_API_KEY no seu arquivo .env.")
            return

        texto_ficha = self.txt_ficha_entrada.get("1.0", "end").strip()
        imagens = list(self.imagens_ficha)

        if not texto_ficha and not imagens:
            messagebox.showwarning(
                "Ficha vazia",
                "Cole o texto da ficha técnica ou anexe ao menos uma imagem antes de gerar o JSON.",
            )
            return

        modelo = self.var_modelo.get().strip() or "gemini-3.5-flash-lite"
        destaque_padrao = bool(self.var_destaque.get())

        self.gerando_json = True
        self.btn_gerar_json.configure(state="disabled")
        self.lbl_status_json.configure(text="Analisando ficha com Gemini...")

        threading.Thread(
            target=self._executar_geracao_json,
            args=(api_key, modelo, texto_ficha, imagens, destaque_padrao),
            daemon=True,
        ).start()

    def _executar_geracao_json(
        self,
        api_key: str,
        modelo: str,
        texto_ficha: str,
        imagens: list[str],
        destaque_padrao: bool,
    ):
        try:
            client = genai.Client(api_key=api_key)
            dados_json = extrair_ficha_com_gemini(
                client=client,
                modelo=modelo,
                texto_ficha=texto_ficha,
                caminhos_imagens=imagens,
                destaque_padrao=destaque_padrao,
            )
            json_formatado = json.dumps(dados_json, ensure_ascii=False, indent=2)

            def _preencher():
                self.txt_json_saida.delete("1.0", "end")
                self.txt_json_saida.insert("1.0", json_formatado)
                self.lbl_status_json.configure(text="JSON gerado com sucesso!")

            self.root.after(0, _preencher)
        except Exception as exc:
            erro_msg = str(exc)

            def _erro():
                self.lbl_status_json.configure(text="Erro ao gerar JSON.")
                messagebox.showerror("Erro na extração", f"Não foi possível gerar o JSON:\n{erro_msg}")

            self.root.after(0, _erro)
        finally:
            self.gerando_json = False
            self.root.after(0, lambda: self.btn_gerar_json.configure(state="normal"))

    def _copiar_json(self):
        conteudo = self.txt_json_saida.get("1.0", "end").strip()
        if not conteudo:
            messagebox.showinfo("Vazio", "Nenhum JSON gerado para copiar.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(conteudo)
        self.root.update()
        self.lbl_status_json.configure(text="JSON copiado para a área de transferência!")

    def _salvar_arquivo_json(self):
        conteudo = self.txt_json_saida.get("1.0", "end").strip()
        if not conteudo:
            messagebox.showinfo("Vazio", "Nenhum JSON gerado para salvar.")
            return

        nome_sugerido = "imovel.json"
        try:
            obj = json.loads(conteudo)
            titulo = obj.get("titulo", "")
            if titulo:
                nome_sugerido = f"{limpar_slug_arquivo(titulo, fallback='imovel')}.json"
        except Exception:
            pass

        pasta_inicial = self.var_saida.get().strip() or self.var_origem.get().strip() or os.getcwd()
        caminho = filedialog.asksaveasfilename(
            initialdir=pasta_inicial,
            initialfile=nome_sugerido,
            defaultextension=".json",
            filetypes=[("Arquivo JSON", "*.json"), ("Todos os arquivos", "*.*")],
            title="Salvar JSON do imóvel",
        )
        if not caminho:
            return

        with open(caminho, "w", encoding="utf-8") as f:
            f.write(conteudo + "\n")

        self.lbl_status_json.configure(text=f"Salvo em {os.path.basename(caminho)}")


if __name__ == "__main__":
    root_tk = tk.Tk()
    app = OrganizadorApp(root_tk)
    root_tk.mainloop()