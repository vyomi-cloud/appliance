#!/usr/bin/env python3
"""LoRA / QLoRA SFT for the Vyomi SLM (Qwen2.5-1.5B/3B-Instruct) with TRL + PEFT.

Heavy libraries are imported lazily: --help and --dry-run need nothing but python3.
NOT RUN in this repo (needs a GPU). TRL/PEFT APIs move; items marked UNVERIFIED must be checked against the installed versions.
"""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REQUIRED = ["model_name", "train_file", "output_dir", "quantization", "lora_r", "lora_alpha", "lora_dropout",
            "target_modules", "max_length", "epochs", "learning_rate", "per_device_batch_size", "grad_accum_steps",
            "seed", "precision", "loss_mode"]
ALLOWED_MODELS = ("Qwen/Qwen2.5-1.5B-Instruct", "Qwen/Qwen2.5-3B-Instruct")


def _scalar(v):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        return [_scalar(x) for x in v[1:-1].split(",") if x.strip()]
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    for t in (int, float):
        try:
            return t(v)
        except ValueError:
            pass
    return v.strip("'\"")


def load_config(path):
    try:
        import yaml  # optional
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        cfg = {}
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.split(" #")[0].rstrip() if " #" in line else line.rstrip()
                if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
                    continue
                k, v = line.split(":", 1)
                cfg[k.strip()] = _scalar(v)
        return cfg


def validate_config(cfg):
    errs = [("missing config key: " + k) for k in REQUIRED if k not in cfg]
    if not errs:
        if cfg["model_name"] not in ALLOWED_MODELS:
            errs.append("model_name must be one of %s" % (ALLOWED_MODELS,))
        if cfg["quantization"] not in ("none", "4bit"):
            errs.append("quantization must be none|4bit")
        if cfg["precision"] not in ("auto", "bf16", "fp16"):
            errs.append("precision must be auto|bf16|fp16")
        if cfg["loss_mode"] not in ("manual_mask", "assistant_only_loss"):
            errs.append("loss_mode must be manual_mask|assistant_only_loss")
        if not isinstance(cfg["target_modules"], list) or not cfg["target_modules"]:
            errs.append("target_modules must be a non-empty list")
    return errs


def check_data(path):
    n, kinds, chars, bad = 0, {}, 0, 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            m = r.get("messages") or []
            if not m or m[-1].get("role") != "assistant" or not any(x.get("role") == "assistant" for x in m):
                bad += 1
            n += 1
            kinds[r.get("kind", "?")] = kinds.get(r.get("kind", "?"), 0) + 1
            chars += sum(len(x.get("content", "")) for x in m)
    return {"records": n, "kinds": kinds, "approx_tokens": chars // 4, "bad": bad}


def resolve(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def dry_run(cfg):
    errs = validate_config(cfg)
    train = resolve(cfg.get("train_file", ""))
    if not os.path.exists(train):
        errs.append("train file not found: %s (run prepare_data.py)" % train)
    if errs:
        print("DRY-RUN FAILED:\n  " + "\n  ".join(errs), file=sys.stderr)
        return 2
    d = check_data(train)
    if d["bad"]:
        print("DRY-RUN FAILED: %d records without a final assistant turn" % d["bad"], file=sys.stderr)
        return 2
    eff = cfg["per_device_batch_size"] * cfg["grad_accum_steps"]
    steps = max(1, d["records"] // eff) * cfg["epochs"]
    print("PLAN (no GPU used, nothing loaded)")
    print("  model        :", cfg["model_name"], "| quantization:", cfg["quantization"], "| precision:", cfg["precision"])
    print("  lora         : r=%s alpha=%s dropout=%s targets=%s" % (cfg["lora_r"], cfg["lora_alpha"], cfg["lora_dropout"], ",".join(cfg["target_modules"])))
    print("  data         : %s records %s ~%s tokens/epoch (chars/4 estimate)" % (d["records"], d["kinds"], d["approx_tokens"]))
    print("  schedule     : epochs=%s eff_batch=%s ~%s optimizer steps, max_length=%s, lr=%s, seed=%s" % (cfg["epochs"], eff, steps, cfg["max_length"], cfg["learning_rate"], cfg["seed"]))
    print("  loss         :", cfg["loss_mode"])
    print("  outputs      : %s/adapter and %s/merged" % (cfg["output_dir"], cfg["output_dir"]))
    return 0


def tokenize_masked(tok, messages, max_length):
    """Loss only on assistant tokens: for each assistant turn i, label = tokens added by templating messages[:i+1]
    beyond templating messages[:i] with the generation prompt. Assumes the template is prefix-stable (true for Qwen2.5)."""
    full = tok.apply_chat_template(messages, tokenize=True, add_generation_prompt=False)
    full = list(full["input_ids"] if isinstance(full, dict) else full)
    labels = [-100] * len(full)
    for i, m in enumerate(messages):
        if m["role"] != "assistant":
            continue
        pre = tok.apply_chat_template(messages[:i], tokenize=True, add_generation_prompt=True)
        pre = list(pre["input_ids"] if isinstance(pre, dict) else pre)
        upto = tok.apply_chat_template(messages[:i + 1], tokenize=True, add_generation_prompt=False)
        upto = list(upto["input_ids"] if isinstance(upto, dict) else upto)
        for j in range(len(pre), min(len(upto), len(full))):
            labels[j] = full[j]
    return {"input_ids": full[:max_length], "labels": labels[:max_length]}


def train(cfg, resume=None):
    import torch  # lazy
    from datasets import load_dataset
    from peft import LoraConfig, get_peft_model, prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig, set_seed
    from trl import SFTConfig, SFTTrainer

    cfg["output_dir"] = resolve(cfg["output_dir"])
    set_seed(cfg["seed"])
    bf16 = cfg["precision"] == "bf16" or (cfg["precision"] == "auto" and torch.cuda.is_available() and torch.cuda.is_bf16_supported())
    dtype = torch.bfloat16 if bf16 else torch.float16
    tok = AutoTokenizer.from_pretrained(cfg["model_name"])
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    kw = {"torch_dtype": dtype}
    if cfg["quantization"] == "4bit":
        kw["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4",
                                                       bnb_4bit_use_double_quant=True, bnb_4bit_compute_dtype=dtype)
    model = AutoModelForCausalLM.from_pretrained(cfg["model_name"], **kw)
    if cfg["quantization"] == "4bit":
        model = prepare_model_for_kbit_training(model, use_gradient_checkpointing=bool(cfg.get("gradient_checkpointing")))
    lcfg = LoraConfig(r=cfg["lora_r"], lora_alpha=cfg["lora_alpha"], lora_dropout=cfg["lora_dropout"],
                      target_modules=cfg["target_modules"], bias="none", task_type="CAUSAL_LM")
    model = get_peft_model(model, lcfg)
    model.print_trainable_parameters()

    files = {"train": resolve(cfg["train_file"])}
    if cfg.get("valid_file") and os.path.exists(resolve(cfg["valid_file"])):
        files["validation"] = resolve(cfg["valid_file"])
    ds = load_dataset("json", data_files=files)
    sft_kw = dict(
        output_dir=cfg["output_dir"], num_train_epochs=cfg["epochs"], learning_rate=cfg["learning_rate"],
        per_device_train_batch_size=cfg["per_device_batch_size"], gradient_accumulation_steps=cfg["grad_accum_steps"],
        warmup_ratio=cfg.get("warmup_ratio", 0.03), weight_decay=cfg.get("weight_decay", 0.0),
        lr_scheduler_type=cfg.get("lr_scheduler", "cosine"), seed=cfg["seed"], bf16=bf16, fp16=not bf16,
        gradient_checkpointing=bool(cfg.get("gradient_checkpointing")), logging_steps=cfg.get("logging_steps", 10),
        save_strategy="epoch", report_to="none")
    collator = None
    if cfg["loss_mode"] == "assistant_only_loss":
        # UNVERIFIED: needs a chat template containing {% generation %} markers; stock Qwen2.5 template has none.
        sft_kw.update(assistant_only_loss=True, max_length=cfg["max_length"])
    else:
        cols = ds["train"].column_names
        ds = ds.map(lambda r: tokenize_masked(tok, r["messages"], cfg["max_length"]), remove_columns=cols)
        # UNVERIFIED: argument names (max_length vs max_seq_length, dataset_kwargs.skip_prepare_dataset) differ across TRL versions.
        sft_kw.update(max_length=cfg["max_length"], dataset_kwargs={"skip_prepare_dataset": True}, remove_unused_columns=False)

        def collator(batch):
            n = max(len(b["input_ids"]) for b in batch)
            pad = tok.pad_token_id
            return {
                "input_ids": torch.tensor([b["input_ids"] + [pad] * (n - len(b["input_ids"])) for b in batch]),
                "attention_mask": torch.tensor([[1] * len(b["input_ids"]) + [0] * (n - len(b["input_ids"])) for b in batch]),
                "labels": torch.tensor([b["labels"] + [-100] * (n - len(b["labels"])) for b in batch]),
            }
    trainer = SFTTrainer(model=model, args=SFTConfig(**sft_kw), train_dataset=ds["train"],
                         eval_dataset=ds.get("validation"), data_collator=collator, processing_class=tok)
    trainer.train(resume_from_checkpoint=resume)
    adir = os.path.join(cfg["output_dir"], "adapter")
    trainer.model.save_pretrained(adir)
    tok.save_pretrained(adir)
    if cfg.get("save_merged", True):
        # Merge on a fresh 16-bit base (merging into a 4-bit base is lossy/unsupported).
        from peft import PeftModel
        base = AutoModelForCausalLM.from_pretrained(cfg["model_name"], torch_dtype=dtype)
        merged = PeftModel.from_pretrained(base, adir).merge_and_unload()
        mdir = os.path.join(cfg["output_dir"], "merged")
        merged.save_pretrained(mdir, safe_serialization=True)
        tok.save_pretrained(mdir)
    print("done:", cfg["output_dir"])
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="LoRA SFT for the Vyomi SLM (lazy imports; --dry-run needs no GPU/packages)")
    ap.add_argument("--config", default=os.path.join(HERE, "config.yaml"))
    ap.add_argument("--dry-run", action="store_true", help="validate config + data, print the plan, exit")
    ap.add_argument("--data-dir", help="override: directory holding train.jsonl / valid.jsonl")
    ap.add_argument("--model", help="override model_name")
    ap.add_argument("--resume", help="checkpoint path to resume from")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.model:
        cfg["model_name"] = a.model
    if a.data_dir:
        cfg["train_file"] = os.path.join(a.data_dir, "train.jsonl")
        cfg["valid_file"] = os.path.join(a.data_dir, "valid.jsonl")
    if a.dry_run:
        return dry_run(cfg)
    errs = validate_config(cfg)
    if errs:
        print("\n".join(errs), file=sys.stderr)
        return 2
    return train(cfg, a.resume)


if __name__ == "__main__":
    sys.exit(main())
