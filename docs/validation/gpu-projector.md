# 圖片編碼裝置驗證（2026-12-18）

## CachyOS 實機

CachyOS Linux x86_64、KDE、Python 3.13.12，NVIDIA GeForce RTX 5060 Laptop GPU。使用 llama.cpp 0.4.0-dev，build 10819，commit `be3761e`。本次 `--doctor` 八項通過。CUDA0 回報 7,767 MiB 中有 7,598 MiB 可用，模型與 projector 加上餘裕估計需要 5,001 MiB。

| 輸入 | SHA-256 |
| --- | --- |
| `gemma-4-E2B-it-UD-Q4_K_XL.gguf` | `b52f438017efaec5debf1c0d8be690571e212a07c312f1102bbce927258cfc32` |
| `mmproj-F16.gguf` | `140be8d7849741f88c50757d529b84373ee8e27052cc2236855b537f4a8215fa` |
| [合成圖形 PNG](../../benchmark/dataset/generated/gemma4-smoke-shapes.png) | `c367ce7805a3b044a76466f4a68e33457876c3f7a5cd0c40626ee4485adf39c8` |

依[操作文件](../operations.md#圖片編碼與-gpu-選擇)呼叫 CLI 的 `main()`，依序使用三種模式，各自啟動本機子程序和暫存歷史資料庫。先試跑一輪，再於測量輪的伺服器命令附加 `--verbosity 4 --log-file` 與暫存檔路徑。只以合成圖測量，擷取後端和計時欄位後刪除暫存檔。三次皆取得命名建議，結束後均可重新綁定 127.0.0.1:3001。

| 模式 | 語言模型 | CLIP 實際後端 | prompt eval (ms) | eval (ms) | server total (ms) | 整次 CLI (s) |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| auto | CUDA0，36/36 層 | CUDA0 | 358.30 | 875.74 | 1234.03 | 4.688 |
| cpu | CUDA0，36/36 層 | CPU | 780.65 | 902.78 | 1683.43 | 3.874 |
| gpu | CUDA0，36/36 層 | CUDA0 | 383.10 | 881.48 | 1264.58 | 3.701 |

後端讀自 `llama_prepare_model_devices`、`load_tensors` 和 `clip_ctx: CLIP using … backend`。伺服器數據取自 `slot print_timing`，三次都是 829 個輸入 token、83 個生成 token。CLI 用 `time.perf_counter()` 計時，包含啟動、查詢、推論和關閉。每個模式僅記錄一次，快取與查詢成本會影響結果，不能據此推定平均加速幅度或單獨的圖片編碼耗時。

## 模擬與待驗證項目

- `tests/test_gpu.py` 模擬無 NVIDIA 工具的 Linux AMD Vulkan 和 Windows Intel SYCL、多卡、CPU、容量不足、逾時、無法辨識的清單、手動設定與重試邊界。`tests/test_runtime.py` 另涵蓋 NVIDIA 與 Apple Silicon 的記憶體限制。
- 在 Linux 另以測試子程序輸出 500,000 位元組後回報 Vulkan 圖片編碼器初始化失敗並退出。第二個子程序以 CPU 選項啟動，健康檢查與連接埠釋放通過。沒有刻意耗盡實機顯存。
- AMD、Intel、多 GPU、Apple Silicon 與 Windows 實機均待驗證。請沿用相同的模型和圖片，記錄版本、實際後端、各階段耗時及埠釋放結果。
