# 第三者ライセンスの準備メモ

この文書は配布候補の確認用です。最終的なライセンス通知や対応ソース一式の代わりにはなりません。

| 部品 | 公開用ZIPを作るときに確認するもの |
| --- | --- |
| Qt Widgets・Qt Multimedia・Qtプラグイン | 採用したバイナリの正確なバージョンと条件、ライセンス文書、対応ソース、差し替え・再ビルドの案内。 |
| FFmpeg とそのライブラリ | 使用したビルド設定と有効機能、正確なソースとパッチ、適用ライセンス。Qt側から追加されるファイルも確認する。 |
| libdvdnav・libdvdread | 使用したソースのバージョン、オーバーレイを含むパッチ、ビルド設定、ライセンス文書。libdvdcssを同梱しない。 |
| vcpkg の移植用ファイルとその他のDLL | 元の著作権・ライセンス表記を残す。配布物に含まれるファイルを一覧にして、漏れがないことを確認する。 |

参照: [Qtの配布条件](https://www.qt.io/development/open-source-lgpl-obligations)、[FFmpegのライセンス案内](https://ffmpeg.org/legal.html)、[libdvdnavのパッケージ情報](https://vcpkg.io/en/package/libdvdnav.html)。
