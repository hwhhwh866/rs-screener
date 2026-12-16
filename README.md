# 相對強度股票篩選器（GitHub Pages 版）

全美上市股票相對強度篩選：Nasdaq 名單預篩（市值 > US$20 億、股價 ≥ US$10）後掃描約 1,900 隻，
按 RS Rating、RS 線、趨勢、結構、成交量、行業組強度同 A/D 評分。
網站每日美股收市後由 GitHub Actions 自動重跑並更新 `data.json`。

## 部署步驟

1. 在 GitHub 建立新 repository（例如 `rs-screener`），Public。
2. 將本資料夾所有檔案上載到 repository 根目錄（包括 `.github/workflows/update.yml`）。
3. Repository → Settings → Pages → Source 揀「Deploy from a branch」，Branch 揀 `main` / `(root)`，儲存。
4. Repository → Settings → Actions → General → Workflow permissions 揀「Read and write permissions」。
5. 等一兩分鐘，網站會在 `https://<你的用戶名>.github.io/rs-screener/` 上線。
6. 之後香港時間星期二至六朝早 07:30 自動更新；亦可去 Actions 分頁手動 Run workflow。

## 檔案

- `index.html`：網站（手機可用，可搜尋／篩選／排序）
- `data.json`：最新篩選結果（自動更新）
- `screener.py`：篩選程式
- `.github/workflows/update.yml`：每日自動更新排程

數據來源 Yahoo Finance／Nasdaq，未經獨立審計；評分權重未經 backtest，只作觀察名單，唔係投資建議。
