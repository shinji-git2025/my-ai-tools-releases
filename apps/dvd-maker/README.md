# メニュー付きDVDメーカー

Windows 11 x64で、複数の動画から静止画付きの章選択メニューを持つDVD-Video ISOを作ります。初版候補は `v0.1.0` です。

## Windows版

配布ZIPを「すべて展開」し、`DVD-Maker` フォルダーの `Start DVD Maker.cmd` をダブルクリックします。実行に必要なPythonと動画処理ツールはZIPに同梱されています。起動時に開く端末は、DVDメーカーを閉じるまで開いておいてください。

1. 動画を追加します。アイコンにマウスを重ねると機能名が表示されます。
2. 「映像で章を指定」で位置を選びます。「プロジェクトを保存」で動画の順番や編集中の章を保存できます。
3. 「メニューを確認」で静止画、章名、ページ移動を確認します。
4. 「ISOを作成」でPCに保存し、Windowsの「ディスク イメージの書き込み」でDVD-Rに書き込みます。

プロジェクトには素材への参照が保存されます。素材を移動した場合は、プロジェクトを開くときに場所を選び直してください。

## ソースから起動

Linuxの開発環境では、Python 3、Tk、Pillow、FFmpeg（ffprobe・ffplayを含む）、dvdauthor、spumux、genisoimage、Noto Sans CJKを用意し、このフォルダーで `python3 app.py` を実行します。Windows版の起動ファイルは配布ZIPと同じ `runtime/`、`tools/`、`fonts/` の配置を前提とします。依存ツールの入手元は [THIRD-PARTY.txt](THIRD-PARTY.txt) を参照してください。

- [仕様書](SPEC.md)
- [開発指示書と実機確認手順](PROMPT.md)
