import os
import re
import torch
import torch.nn as nn
import torch.nn.functional as F
from flask import Flask, request, jsonify
from flask_cors import CORS

# ==========================================
# KOJOKO v5.8 — API SERVER
# Architecture matches the original Colab cell 203.
# ==========================================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "kojoko_v58_trained.pt")

DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu")


class KOJOKO58(nn.Module):
    def __init__(self, vocab_size, context_length=80):
        super().__init__()

        self.token_embedding = nn.Embedding(vocab_size, 128)
        self.position_embedding = nn.Embedding(context_length, 128)

        self.attention = nn.MultiheadAttention(
            128, 4, batch_first=True
        )

        self.norm1 = nn.LayerNorm(128)
        self.norm2 = nn.LayerNorm(128)

        self.feed_forward = nn.Sequential(
            nn.Linear(128, 256),
            nn.ReLU(),
            nn.Linear(256, 128)
        )

        self.output = nn.Linear(128, vocab_size)
        self.context_length = context_length

    def forward(self, x):
        _, seq_len = x.shape
        positions = torch.arange(seq_len, device=x.device)

        x = (
            self.token_embedding(x)
            + self.position_embedding(positions)
        )

        mask = torch.triu(
            torch.ones(
                seq_len, seq_len,
                device=x.device,
                dtype=torch.bool
            ),
            diagonal=1
        )

        attention_output, _ = self.attention(
            x, x, x,
            attn_mask=mask,
            need_weights=False
        )

        x = self.norm1(x + attention_output)
        x = self.norm2(x + self.feed_forward(x))
        return self.output(x)


def load_model():
    if not os.path.isfile(MODEL_PATH):
        raise FileNotFoundError(
            f"Model file not found: {MODEL_PATH}. "
            "Put kojoko_v58_trained.pt beside server.py."
        )

    # Checkpoint contains only tensors and basic Python data.
    checkpoint = torch.load(
        MODEL_PATH,
        map_location=DEVICE,
        weights_only=True
    )

    vocab = checkpoint["vocab_tokens"]
    context_length = int(checkpoint["context_length"])

    if checkpoint.get("version") != "5.8":
        raise ValueError("Expected KOJOKO checkpoint version 5.8.")

    token_to_id = {token: i for i, token in enumerate(vocab)}
    id_to_token = {i: token for i, token in enumerate(vocab)}

    model = KOJOKO58(
        vocab_size=len(vocab),
        context_length=context_length
    ).to(DEVICE)

    model.load_state_dict(checkpoint["model_state_dict"], strict=True)
    model.eval()

    return model, token_to_id, id_to_token, context_length


model, token_to_id, id_to_token, CONTEXT_LENGTH = load_model()

app = Flask(__name__)
CORS(app)

SPECIAL_TOKENS = {
    "<PAD>", "<UNK>", "<BOS>", "<EOS>", "<USER>", "<ASSISTANT>"
}

def tokenize(text):
    # Same tokenization pattern used in the original v5.8 notebook.
    return re.findall(r"\w+|[^\w\s]", text.lower())


def clean_decoded_tokens(tokens):
    text = " ".join(tokens)
    # Restore natural punctuation spacing.
    text = re.sub(r"\s+([.,!?;:%)\]}])", r"\1", text)
    text = re.sub(r"([(\\[{])\s+", r"\1", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


@torch.inference_mode()
def generate_reply(message, max_new_tokens=60, temperature=0.8, top_k=30):
    if not isinstance(message, str) or not message.strip():
        return ""

    # Match the v5.8 training sequence format:
    # <BOS> <USER> user words <ASSISTANT> assistant continuation
    tokens = ["<BOS>", "<USER>"] + tokenize(message) + ["<ASSISTANT>"]
    ids = [
        token_to_id.get(token, token_to_id["<UNK>"])
        for token in tokens
    ]

    generated_tokens = []
    temperature = max(0.1, min(float(temperature), 2.0))
    max_new_tokens = max(1, min(int(max_new_tokens), 120))
    top_k = max(0, min(int(top_k), len(token_to_id)))

    for _ in range(max_new_tokens):
        context = ids[-CONTEXT_LENGTH:]
        x = torch.tensor([context], dtype=torch.long, device=DEVICE)

        # The training model returns logits for every position.
        logits = model(x)[0, -1, :] / temperature

        # Do not let the model emit role/control tokens as ordinary text.
        for special in ("<PAD>", "<BOS>", "<USER>", "<ASSISTANT>"):
            special_id = token_to_id.get(special)
            if special_id is not None:
                logits[special_id] = -float("inf")

        if top_k > 0:
            values, _ = torch.topk(logits, min(top_k, logits.numel()))
            cutoff = values[-1]
            logits[logits < cutoff] = -float("inf")

        probabilities = F.softmax(logits, dim=-1)
        if not torch.isfinite(probabilities).all() or probabilities.sum() <= 0:
            break

        next_id = torch.multinomial(probabilities, 1).item()
        next_token = id_to_token[next_id]

        if next_token == "<EOS>":
            break

        ids.append(next_id)
        if next_token not in SPECIAL_TOKENS:
            generated_tokens.append(next_token)

    return clean_decoded_tokens(generated_tokens)


@app.get("/")
def index():
    return jsonify({
        "name": "KOJOKO",
        "version": "5.8",
        "status": "online",
        "device": str(DEVICE)
    })


@app.get("/health")
def health():
    return jsonify({
        "ok": True,
        "model": "KOJOKO v5.8",
        "vocab_size": len(token_to_id),
        "context_length": CONTEXT_LENGTH,
        "device": str(DEVICE)
    })


@app.post("/chat")
def chat():
    data = request.get_json(silent=True) or {}
    message = data.get("message", "")

    if not isinstance(message, str) or not message.strip():
        return jsonify({"error": "Поле message должно содержать текст."}), 400

    try:
        reply = generate_reply(
            message=message,
            max_new_tokens=data.get("max_new_tokens", 60),
            temperature=data.get("temperature", 0.8),
            top_k=data.get("top_k", 30)
        )
        return jsonify({
            "reply": reply,
            "model": "KOJOKO v5.8"
        })
    except (TypeError, ValueError) as error:
        return jsonify({"error": str(error)}), 400
    except Exception as error:
        app.logger.exception("KOJOKO generation failed")
        return jsonify({"error": "Ошибка генерации ответа."}), 500


if __name__ == "__main__":
    # Render and similar hosts provide PORT automatically.
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
