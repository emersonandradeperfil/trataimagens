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


def calcular_saida_padrao(pasta_origem: str, nome_pasta_saida: str = "tratadas") -> str:
    origem_limpa = os.path.abspath(pasta_origem)
    pasta_pai = os.path.dirname(origem_limpa)
    # Se estiver na raiz de um drive (ex: C:\), usa a própria pasta
    base_saida = pasta_pai if pasta_pai and pasta_pai != origem_limpa else origem_limpa
    return os.path.join(base_saida, nome_pasta_saida)


def limpar_nome_pasta(nome: str) -> str:
    texto = (nome or "Outros").strip()
    if not texto:
        return "Outros"
    # Remove caracteres inválidos no Windows/Linux/macOS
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
        # Garantia extra caso venha algo fora do JSON puro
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
        self.root.title("Trata Imagens")
        self.root.geometry("760x580")
        self.root.minsize(680, 520)

        self.processando = False
        self._ultima_saida_sugerida = ""
        self._montar_ui()

    def _montar_ui(self):
        pad = {"padx": 14, "pady": 6}

        frame_topo = ttk.LabelFrame(self.root, text="Pastas", padding=10)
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

        frame_cfg = ttk.LabelFrame(self.root, text="Compressão WebP & Gemini", padding=10)
        frame_cfg.pack(fill="x", **pad)

        ttk.Label(frame_cfg, text="Largura máx. (px):").grid(row=0, column=0, sticky="w")
        self.var_largura = tk.StringVar(value="1600")
        ttk.Entry(frame_cfg, textvariable=self.var_largura, width=10).grid(row=0, column=1, sticky="w", padx=(4, 16))

        ttk.Label(frame_cfg, text="Qualidade WebP (1-100):").grid(row=0, column=2, sticky="w")
        self.var_qualidade = tk.StringVar(value="82")
        ttk.Entry(frame_cfg, textvariable=self.var_qualidade, width=8).grid(row=0, column=3, sticky="w", padx=(4, 16))

        ttk.Label(frame_cfg, text="Modelo Gemini:").grid(row=0, column=4, sticky="w")
        self.var_modelo = tk.StringVar(value=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
        ttk.Entry(frame_cfg, textvariable=self.var_modelo, width=22).grid(row=0, column=5, sticky="w", padx=4)

        frame_acoes = ttk.Frame(self.root, padding=(14, 2, 14, 2))
        frame_acoes.pack(fill="x")

        self.btn_iniciar = ttk.Button(frame_acoes, text="Iniciar Tratamento e Organização", command=self._iniciar)
        self.btn_iniciar.pack(side="left")

        self.btn_limpar = ttk.Button(frame_acoes, text="Limpar log", command=self._limpar_log)
        self.btn_limpar.pack(side="left", padx=(8, 0))

        self.lbl_status = ttk.Label(frame_acoes, text="")
        self.lbl_status.pack(side="left", padx=12)

        self.barra = ttk.Progressbar(self.root, mode="determinate")
        self.barra.pack(fill="x", padx=14, pady=(6, 4))

        frame_log = ttk.LabelFrame(self.root, text="Log de execução", padding=8)
        frame_log.pack(fill="both", expand=True, **pad)

        self.txt_log = scrolledtext.ScrolledText(frame_log, height=14, state="disabled", font=("Consolas", 9))
        self.txt_log.pack(fill="both", expand=True)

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
            # Atualiza automaticamente se estiver vazio ou se ainda for a sugestão anterior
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


if __name__ == "__main__":
    root_tk = tk.Tk()
    app = OrganizadorApp(root_tk)
    root_tk.mainloop()