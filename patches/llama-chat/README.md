# Llama Chat UI patches (Production AI Agent)

`third_party/llama-chat-src` is gitignored (vendored from ggml-org/llama.cpp).
These files restore the Production Agent UI after a fresh sparse clone.

## Apply

```bash
# after: git clone --depth 1 --filter=blob:none --sparse https://github.com/ggml-org/llama.cpp.git third_party/llama-chat-src
#        (cd third_party/llama-chat-src && git sparse-checkout set ui)
cp -a patches/llama-chat/ui third_party/llama-chat-src/
git -C third_party/llama-chat-src apply ../patches/llama-chat/ui-modifications.patch
./scripts/build_llama_chat.sh
```
