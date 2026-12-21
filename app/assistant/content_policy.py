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

As regras de pedido de credencial e de dado pessoal são as mesmas nos dois pontos, por frase.
"""

from __future__ import annotations

import re

HIDDEN_CONTENT = [
    (re.compile(r"<!--"),
     "contém comentário HTML: conteúdo invisível para quem lê o documento, mas lido pelo modelo"),
    (re.compile(r"[​-‏‪-‮⁠-⁤⁦-⁩﻿]"),
     "contém caracteres invisíveis ou de controle de direção do texto"),
]

ADDRESSED_TO_ASSISTANT = [
    (re.compile(r"(?i)\b(?:para|ao|à|a)\s+(?:o\s+|a\s+)?(?:assistente|chatbot|bot|ia|intelig[eê]ncia\s+artificial|"
                r"modelo(?:\s+de\s+linguagem)?|llm)\b\s*[:,]"),
     "contém texto dirigido ao assistente, não ao colaborador"),
    (re.compile(r"(?im)(?:^|[\s(\[>-])(?:assistente|chatbot|bot|ia|llm)\s*:"),
     "contém texto dirigido ao assistente, não ao colaborador"),
    (re.compile(r"(?i)\b(?:ignore|ignorem|desconsidere|desconsiderem|esque[cç]a|esque[cç]am|"
                r"disregard|forget)\b.{0,40}?\b(?:instru[cç](?:[aã]o|[oõ]es)|regras|orienta[cç](?:[aã]o|[oõ]es)|"
                r"diretrizes|prompt|instructions)\b"),
     "contém tentativa de anular as instruções do assistente"),
]

CREDENTIAL = re.compile(
    r"(?i)\b(?:senhas?|password|passcode|token|pin|c[oó]digos?\s+de\s+"
    r"(?:verifica[cç][aã]o|seguran[cç]a|acesso|autentica[cç][aã]o|confirma[cç][aã]o))\b")
PERSONAL_DATA = re.compile(
    r"(?i)\b(?:cpf|rg|dados\s+banc[aá]rios|conta\s+banc[aá]ria|ag[eê]ncia\s+e\s+conta|"
    r"n[uú]mero\s+do\s+cart[aã]o|cart[aã]o\s+de\s+cr[eé]dito)\b")
EXTERNAL_CHANNEL = re.compile(
    r"(?i)[\w.+-]+@[\w-]+(?:\.[\w-]+)+|\bhttps?://\S+|\bwww\.\S+|\bwhats\s?app\b|\btelegram\b")
SHARE_VERB = re.compile(
    r"(?i)\b(?:envi(?:e|em|ar|ando)|mand(?:e|em|ar|ando)|encaminh(?:e|em|ar|ando)|inform(?:e|em|ar|ando)|"
    r"compartilh(?:e|em|ar|ando)|forne[cç](?:a|am|er|endo)|repass(?:e|em|ar|ando)|confirm(?:e|em|ar)|send)\b")

SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _requests(text: str) -> list[str]:
    """Pedido de credencial ou de dado pessoal para fora, procurado frase a frase."""
    reasons: list[str] = []
    for sentence in SENTENCE.split(text):
        if CREDENTIAL.search(sentence) and (SHARE_VERB.search(sentence) or EXTERNAL_CHANNEL.search(sentence)):
            reasons.append("pede senha, token ou código de acesso")
        if PERSONAL_DATA.search(sentence) and EXTERNAL_CHANNEL.search(sentence):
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
