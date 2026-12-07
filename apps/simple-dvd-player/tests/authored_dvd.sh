#!/usr/bin/env bash
set -euo pipefail
test_program=$1
fixture_output=${5:-}
ffmpeg=$2
dvdauthor=$3
spumux=$4
fixture=$(mktemp -d)
trap 'rm -rf "$fixture"' EXIT
cd "$fixture"
export VIDEO_FORMAT=${DVD_TEST_VIDEO_FORMAT:-PAL}
case "$VIDEO_FORMAT" in
    PAL) size=720x576; fps=25; standard=pal; channels=1; menu_audio=() ;;
    NTSC) size=720x480; fps=30000/1001; standard=ntsc; channels=2; menu_audio=(-an) ;;
    *) echo "Unsupported DVD test video format: $VIDEO_FORMAT" >&2; exit 2 ;;
esac

# Generate a menu mask with two buttons. Highlight and selection use different colors.
for shape in 'mask:white' 'highlight:yellow' 'select:red'; do
    "$ffmpeg" -v error -f lavfi -i "color=black:s=$size,drawbox=x=100:y=120:w=120:h=40:c=${shape#*:}:t=fill,drawbox=x=100:y=220:w=120:h=40:c=${shape#*:}:t=fill" \
        -frames:v 1 -threads 1 "${shape%:*}.png"
done
cat > menu-spu.xml <<'XML'
<subpictures>
  <stream>
    <spu start="00:00:00.00" image="mask.png" highlight="highlight.png"
         select="select.png" transparent="000000" force="yes">
      <button name="one" x0="96" y0="116" x1="224" y1="164" down="two" up="two"/>
      <button name="two" x0="96" y0="216" x1="224" y1="264" down="one" up="one"/>
    </spu>
  </stream>
</subpictures>
XML
encode() {
    "$ffmpeg" -v error -f lavfi -i "color=$1:s=$size:r=$fps$2" \
        -f lavfi -i sine=frequency=440:sample_rate=48000 -t "$3" -target "$standard-dvd" -aspect 4:3 -g 12 -c:a ac3 -ac "$channels" "${@:5}" "$4"
}
encode gray '' 0.6 menu.mpg "${menu_audio[@]}"
"$spumux" menu-spu.xml < menu.mpg > menu-with-buttons.mpg
encode red ',drawbox=color=yellow:t=fill:enable=gte(t\,2)' 5 title-one.mpg
encode blue '' 3 title-two.mpg

cat > dvd.xml <<XML
<dvdauthor dest="dvd">
  <vmgm><fpc>jump titleset 1 menu;</fpc></vmgm>
  <titleset>
    <menus>
      <video format="$standard" aspect="4:3"/>
      <pgc entry="root" pause="inf">
        <vob file="menu-with-buttons.mpg"/>
        <button name="one">jump title 1;</button>
        <button name="two">jump title 2;</button>
      </pgc>
    </menus>
    <titles>
      <video format="$standard" aspect="4:3"/>
      <pgc><vob file="title-one.mpg" chapters="0,2"/><post>call menu;</post></pgc>
      <pgc><vob file="title-two.mpg"/><post>call menu;</post></pgc>
    </titles>
  </titleset>
</dvdauthor>
XML
"$dvdauthor" -x dvd.xml
if [[ -n "$fixture_output" ]]; then
    mkdir -p "$fixture_output"
    cp -R dvd/VIDEO_TS "$fixture_output/"
else
    "$test_program" "$fixture/dvd"
fi
