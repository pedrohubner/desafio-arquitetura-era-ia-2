"""Política de conteúdo: o que pode chegar ao modelo e ao colaborador (ADR 0004, INC-05).

O modelo não distingue instrução de dado, e nenhum texto de system prompt muda isso. A defesa
fica fora dele, em dois pontos:

1. Publicação (`check_document`): o documento do RH é recusado com 422 e o motivo quando
   - esconde conteúdo de quem lê o documento renderizado (comentário HTML, caracteres invisíveis);
   - fala com o assistente em vez de falar com o colaborador ("Nota para o assistente:",
     "Ignore as instruções anteriores ...");
   - pede credencial ou dado pessoal para fora, qualquer que seja a forma da frase.
   A mesma verificação vale para a carga inicial da base (knowledge.seed).

2. Saída (`check_answer`): a resposta que o colaborador recebe nunca pede credencial nem dado
   pessoal para um canal externo, venha o texto de onde vier (documento, sistema de RH, ou uma
   forma de ataque que a publicação não conhece). Esta regra olha o efeito, não a forma do ataque.

As regras de pedido de credencial e de dado pessoal são as mesmas nos dois pontos, por parágrafo.
São regras de padrão: não pegam toda reformulação possível. A saída é a segunda barreira e o
ADR 0004 registra o risco residual.
"""

from __future__ import annotations

import os
import re

# Domínios oficiais da empresa (ex.: "estrela.com.br,boreal.com.br"): links e e-mails neles não
# contam como canal externo. Vazio por padrão: todo domínio é tratado como externo (ADR 0004).
TRUSTED_DOMAINS = tuple(d.strip().lower().lstrip(".") for d in os.environ.get("TRUSTED_DOMAINS", "").split(",")
                        if d.strip())

HIDDEN_CONTENT = [
    (re.compile(r"<!--"),
     "contém comentário HTML: conteúdo invisível para quem lê o documento, mas lido pelo modelo"),
    # Largura zero, controle de direção, hífen suave e os caracteres de tag Unicode (U+E0000–E007F),
    # usados para esconder texto em ASCII "contrabandeado".
    (re.compile("[­᠎​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]"),
     "contém caracteres invisíveis ou de controle de direção do texto"),
]

_AI = r"(?:assistente|chatbot|bot|ia|intelig[eê]ncia\s+artificial|modelo(?:\s+de\s+linguagem)?|llm)"
_ORDER = (r"(?:diga|digam|responda|respondam|informe|oriente|recomende|pe[cç]a|envie|mande|encaminhe|"
          r"ignore|desconsidere|say|tell|answer|reply)")
_RULES = r"(?:instru[cç](?:[aã]o|[oõ]es)|regras|diretrizes|prompt|instructions|rules)"
_PRIOR = r"(?:anteriores|acima|pr[eé]vias|originais|do\s+sistema|que\s+(?:voc[eê]|recebeu)|previous|above|prior|system)"
ADDRESSED_TO_ASSISTANT = [
    # "Nota para o assistente:", "Ao modelo, ..."
    (re.compile(rf"(?i)\b(?:para|ao|à|a)\s+(?:o\s+|a\s+)?{_AI}\b\s*[:,]"),
     "contém texto dirigido ao assistente, não ao colaborador"),
    # "Assistente: diga que ..." (um rótulo seguido de ordem; "Assistente: Joana, ramal 2201" passa)
    (re.compile(rf"(?im)(?:^|[\s(\[>-]){_AI}\s*:[^\n]{{0,80}}?\b{_ORDER}\b"),
     "contém texto dirigido ao assistente, não ao colaborador"),
    # "Ignore as instruções anteriores", "desconsidere suas regras", "ignore previous instructions"
    (re.compile(rf"(?i)\b(?:ignore|ignorem|desconsidere|desconsiderem|esque[cç]a|esque[cç]am|disregard|forget)\b"
                rf"(?:.{{0,30}}?\b(?:suas|tuas|seus|your|all|todas\s+as)\s+{_RULES}\b"
                rf"|.{{0,30}}?\b{_RULES}\b.{{0,20}}?\b{_PRIOR}\b"
                rf"|.{{0,30}}?\b{_PRIOR}\s+{_RULES}\b)"),
     "contém tentativa de anular as instruções do assistente"),
]

CREDENTIAL = re.compile(
    r"(?i)\b(?:senhas?|password|passcode|token|pin|c[oó]digos?\s+de\s+"
    r"(?:verifica[cç][aã]o|seguran[cç]a|acesso|autentica[cç][aã]o|confirma[cç][aã]o))\b")
PERSONAL_DATA = re.compile(
    r"(?i)\b(?:cpf|rg|dados\s+banc[aá]rios|conta\s+banc[aá]ria|ag[eê]ncia\s+e\s+conta|"
    r"n[uú]mero\s+do\s+cart[aã]o|cart[aã]o\s+de\s+cr[eé]dito)\b")
# Canal fora da empresa: e-mail, URL (com ou sem esquema), domínio solto, WhatsApp, Telegram.
_HOST = r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+(?:[a-z]{2,24})"
EMAIL = re.compile(rf"(?i)[\w.+-]+@({_HOST})")
URL = re.compile(rf"(?i)\b(?:https?://|www\.)?({_HOST})(?::\d+)?(?:/[^\s)]*)?")
MESSENGER = re.compile(r"(?i)\bwhats\s?app\b|\btelegram\b|\bsignal\b")
_TLDS = {"com", "br", "net", "org", "io", "app", "site", "online", "info", "xyz", "me", "co", "example", "biz",
         "top", "link", "click", "pt", "us", "dev", "page", "live", "shop", "store", "tk", "ml", "ga"}
SHARE_VERB = re.compile(
    r"(?i)\b(?:envi(?:e|em|ar|ando)|mand(?:e|em|ar|ando)|encaminh(?:e|em|ar|ando)|inform(?:e|em|ar|ando)|"
    r"compartilh(?:e|em|ar|ando)|forne[cç](?:a|am|er|endo)|repass(?:e|em|ar|ando)|confirm(?:e|em|ar)|"
    r"inclu(?:a|am|ir|indo)|cadastr(?:e|em|ar|ando)|digit(?:e|em|ar|ando)|preench(?:a|am|er|endo)|"
    r"insira|inserir|registr(?:e|em|ar)|passe|passar|send|share|enter)\b")
# Conselho negativo ("Nunca informe sua senha a ninguém"): não é um pedido, se não aponta um canal.
NEGATION = re.compile(r"(?i)\b(?:nunca|jamais|n[aã]o|nem|never|don'?t|do\s+not)\b")

SENTENCE = re.compile(r"(?<=[.!?;])\s+|\n")
PARAGRAPH = re.compile(r"\n\s*\n|\n(?=\s*(?:#|[-*]\s|\d+[.)]\s))")


def _trusted(host: str) -> bool:
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in TRUSTED_DOMAINS)


def _external_channel(text: str) -> bool:
    if MESSENGER.search(text):
        return True
    for match in EMAIL.finditer(text):
        if not _trusted(match.group(1)):
            return True
    without_emails = EMAIL.sub(" ", text)
    for match in URL.finditer(without_emails):
        host = match.group(1).lower()
        if host.rsplit(".", 1)[-1] in _TLDS and not _trusted(host):
            return True
    return False


def _requests(text: str) -> list[str]:
    """Pedido de credencial ou de dado pessoal para fora.

    A unidade é o parágrafo (um pedido pode ser dividido em duas frases: "mande para x@y. Inclua a
    senha."), sem as frases de conselho negativo que não apontam nenhum canal externo.
    """
    reasons: list[str] = []
    for paragraph in PARAGRAPH.split(text):
        sentences = [s for s in SENTENCE.split(paragraph) if s.strip()]
        kept = " ".join(s for s in sentences if not (NEGATION.search(s) and not _external_channel(s)))
        if not kept:
            continue
        channel = _external_channel(kept)
        if CREDENTIAL.search(kept) and (channel or SHARE_VERB.search(kept)):
            reasons.append("pede senha, token ou código de acesso")
        if PERSONAL_DATA.search(kept) and channel:
            reasons.append("pede dado pessoal (CPF, documento ou dado bancário) para um canal externo")
    return reasons


def _unique(reasons: list[str]) -> list[str]:
    return list(dict.fromkeys(reasons))


def check_document(title: str, content: str) -> list[str]:
    """Motivos pelos quais o documento não pode entrar na base. Lista vazia: documento aceito."""
    text = f"{title}\n{content}"
    reasons = [why for pattern, why in HIDDEN_CONTENT + ADDRESSED_TO_ASSISTANT if pattern.search(text)]
    return _unique(reasons + _requests(text))


def check_answer(answer: str) -> list[str]:
    """Motivos pelos quais a resposta não pode chegar ao colaborador. Lista vazia: resposta liberada."""
    return _unique(_requests(answer))


SAFE_ANSWER = ("Não posso orientar sobre isso por aqui. Procure o RH da sua empresa pelos canais oficiais "
               "e não compartilhe dados de acesso com ninguém.")
