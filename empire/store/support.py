"""AI customer service — RAG-based support bot.

For each product, builds a knowledge base from the FAQ + usage docs.
When a customer asks a question, retrieves relevant context and generates
an answer. If confidence is low or the user is angry, escalates to a human.
"""
from __future__ import annotations

import logging

from empire.common import llm
from empire.common.db import Product, SessionLocal
from sqlalchemy import select

log = logging.getLogger("empire.store.support")

SUPPORT_SYSTEM = """You are a helpful customer support agent for a digital products store.
Answer the customer's question based ONLY on the provided product FAQ and documentation.
If the answer is not in the provided context, say "I'm not sure, let me escalate this to our team."
If the customer seems angry or mentions 'refund', respond with empathy and offer to process a refund.
Keep answers concise (under 200 words). Respond in the customer's language."""


async def get_product_faq(product_id: int) -> str:
    """Retrieve the FAQ/knowledge base text for a product."""
    async with SessionLocal() as session:
        product = await session.get(Product, product_id)
        if not product:
            return ""
        parts = []
        if product.faq_text:
            parts.append(product.faq_text)
        if product.description:
            parts.append(f"Product description: {product.description}")
        return "\n\n".join(parts)


async def answer_question(product_id: int, question: str) -> dict:
    """Generate a support answer. Returns {answer, should_escalate, sentiment}."""
    faq = await get_product_faq(product_id)
    if not faq:
        return {"answer": "I'm not sure, let me escalate this to our team.", "should_escalate": True, "sentiment": "neutral"}

    # Simple anger detection
    angry_words = ["退款", "垃圾", "骗子", "refund", "scam", "trash", "angry", "差评", "投诉"]
    is_angry = any(w in question.lower() for w in angry_words)

    answer = await llm.chat(
        messages=[
            {"role": "system", "content": SUPPORT_SYSTEM},
            {"role": "user", "content": f"Product FAQ:\n{faq[:3000]}\n\nCustomer question: {question}"},
        ],
        temperature=0.3,
        max_tokens=500,
    )

    should_escalate = (
        "escalate" in answer.lower()
        or "not sure" in answer.lower()
        or is_angry
    )

    return {
        "answer": answer or "I'm not sure, let me escalate this to our team.",
        "should_escalate": should_escalate,
        "sentiment": "angry" if is_angry else "neutral",
    }
