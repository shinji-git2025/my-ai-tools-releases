# Simple DVD Player

Windows 11（64 ビット、x64）用の DVD-Video プレーヤーです。libdvdnav がディスクのメニューやチャプター移動を処理し、FFmpeg が映像と音声をデコードします。

## ライセンス

Simple DVD Player の独自コードは **GPL-3.0-or-later** の条件で提供します。GNU General Public License の第3版の本文は [LICENSE](LICENSE) を参照してください。第3版、または Free Software Foundation が発行するそれ以降の版を選べます。

同梱する第三者ライブラリや vcpkg の移植用ファイルには、それぞれのライセンスが適用されます。[第三者ライセンスの準備メモ](docs/third-party-licenses.md)を参照してください。

## Visual Studio 2022 でビルド

Visual Studio 2022 の「C++ によるデスクトップ開発」、MSVC v143、Windows SDK、CMake 3.22 以降、Git を用意します。次をリポジトリのルートから PowerShell で実行します。vcpkg をすでに導入している場合は、そのディレクトリを `VCPKG_ROOT` に指定してください。

```powershell
git clone https://github.com/microsoft/vcpkg.git C:\dev\vcpkg
$env:VCPKG_ROOT = 'C:\dev\vcpkg'
& "$env:VCPKG_ROOT\bootstrap-vcpkg.bat" -disableMetrics
Set-Location apps\simple-dvd-player
cmake --preset windows-x64
cmake --build --preset windows-release
ctest --preset windows-release
.\out\build\windows-x64\Release\simple-dvd-player.exe
```

Visual Studio の GUI では、構成後に `out\build\windows-x64\SimpleDvdPlayer.sln` を開き、`Release | x64` を選択します。vcpkg の既定構成は Qt を含めてソースからビルドします。すでに Visual Studio 2022 用の Qt 6（Widgets と Multimedia）を導入済みの場合は、別のビルドディレクトリで下記の構成を使えます。libdvdnav と FFmpeg は引き続き vcpkg で管理されます。

```powershell
$env:PATH = 'C:\Qt\6.8.3\msvc2022_64\bin;' + $env:PATH
cmake --preset windows-x64 -B out/build/windows-qt-sdk "-DCMAKE_PREFIX_PATH=C:/Qt/6.8.3/msvc2022_64" -DVCPKG_MANIFEST_NO_DEFAULT_FEATURES=ON
cmake --build out/build/windows-qt-sdk --config Release
```

## 使い方

「DVD ドライブ」で Windows が認識した光学ドライブ（例 `D:\`）を選ぶか、「フォルダ」で `VIDEO_TS` を含む親フォルダを選びます。起動時の引数にも同じパスを指定できます。本アプリは Windows がマウントした DVD のファイルを読み取るので、UDF を読み取れる DVD ドライブが必要です。一般ユーザーの読み取り権限で動作します。

| 操作 | キーまたはボタン |
| --- | --- |
| DVD のボタンを選択 | 映像欄で矢印キー、またはボタンの上にマウスを移動 |
| 決定 | Enter または左クリック |
| 一時停止・再開 | Space または「再生・一時停止」 |
| ルートメニュー | 「DVD メニュー」 |
| チャプター移動 | 「前チャプター」「次チャプター」 |
| 停止 | 「停止」 |

コピー保護のない DVD-Video を使用してください。CSS やリージョン変更は初版の対象外です。

## DLL を含めた配布用フォルダ

アプリディレクトリで、Release ビルドの直後に次を実行します。

```powershell
cmake --install out/build/windows-x64 --config Release --prefix out/package
```

`out\package` 全体を一緒にコピーしてください。実行ファイルは `bin\simple-dvd-player.exe` です。vcpkg がビルド時に配置したライブラリ DLL と、Qt の配布ツールが検出したプラグインを収録します。配布先に Visual C++ ランタイムがなければ、Microsoft の [Visual C++ 2015–2022 再頒布可能パッケージ（x64）](https://aka.ms/vs/17/release/vc_redist.x64.exe) をインストールしてください。第三者に再配布する場合は、Qt、FFmpeg、libdvdnav、libdvdread などのライセンスに従い、該当するライセンス文書とソースコードを用意してください。各 vcpkg パッケージのライセンス文書は `vcpkg_installed\x64-windows\share\<パッケージ名>\copyright` にあります。

## テスト

`ctest --preset windows-release` でドライブパスの変換と DVD サブピクチャの単体テストが動きます。テスト用 DVD を用意したら、フォルダ再生の統合テストも実行できます。統合テストは静止メニューにボタン 2 個、1 本目に赤と黄色のチャプター、2 本目に青い映像がある専用素材を使います。生成するには、Linux で `ffmpeg` と `dvdauthor` を用意し、アプリディレクトリから `bash tests/authored_dvd.sh '' ffmpeg dvdauthor spumux /tmp/simple-dvd-fixture` を実行します。生成先のフォルダ全体を Windows にコピーしてください。

```powershell
cmake --preset windows-x64 "-DDVD_TEST_FIXTURE=C:/DVD Test/検証用 DVD"
cmake --build --preset windows-release
ctest --preset windows-release
```

### Windows 11 の実機確認手順

物理 DVD ドライブ、実スピーカーでの音画同期、開発ツールを入れていない Windows 11 端末への配布は未実施です。以下を Windows 11 x64 端末で確認してください。

1. アプリを通常ユーザーとして起動する。DVD を入れずにドライブを選び、エラーが表示されることを確認する。無効なフォルダを開いた後に、有効な DVD フォルダを開けることも確認する。
2. コピー保護のない自作 DVD を内蔵または USB ドライブに挿入し、表示されたドライブ文字を選ぶ。同じ内容を、日本語と空白を含むパスの `VIDEO_TS` 親フォルダからも開く。
3. 静止メニューで、矢印キーとマウスの選択にハイライトが追従することを確認する。Enter とクリックで異なる本編を選び、映像の余白をクリックしても選択されないことを確認する。
4. 本編で音声が聞こえ、映像と同期することを確認する。一時停止、再開、前後チャプター移動、DVD メニューへの復帰ができ、移動前の映像や音声が残らないことを確認する。
5. 無期限の静止メニューを表示した状態で停止し、同じ DVD を開き直す。
6. Visual Studio、Qt、vcpkg を入れていない端末に `out\package` 全体をコピーする。必要なら x64 ランタイムを導入し、`bin\simple-dvd-player.exe` から起動・再生できることを確認する。

詳しい機能要件は [仕様書](docs/simple-dvd-player-spec.md) を参照してください。
