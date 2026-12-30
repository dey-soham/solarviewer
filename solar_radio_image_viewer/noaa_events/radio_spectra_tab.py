"""
The page Dynamic spectra of the Solar activity window: those of the day,
as lanes on the window's time column or as their archives publish them.

An image only joins the stack once its time axis has been read from its pixels
(:func:`register`). A silent offset is worse than no axis, so anything not
recognised exactly is refused, and stays available as the archive drew it.
EOVSA, OVRO-LWA and Learmonth lanes are made from more than one file
(:mod:`.spectra_reading`), and show the archive's plot in the large view.
"""

import base64
import logging
import os
import re
import shutil
import time
import zlib
from collections import namedtuple
from datetime import datetime
from functools import lru_cache, partial
from itertools import product

import numpy as np
from PyQt5.QtCore import QEvent, QPointF, QRectF, QSettings, QSize, Qt, QUrl, pyqtSignal
from PyQt5.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QFontMetrics,
    QImage,
    QImageReader,
    QImageWriter,
    QKeySequence,
    QPainter,
    QPen,
)
from PyQt5.QtWidgets import (
    QButtonGroup,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QMenu,
    QPushButton,
    QShortcut,
    QSizePolicy,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..processing.figure_colours import figure_palette
from ..solar_context.archives import NotCovered, still_growing, utc_today
from ..ui.activity import ActivityLabel
from ..ui.download_parts import abandon
from ..ui.errors import ask
from ..ui.geometry import bring_forward
from ..ui.messages import SAVING, copy_picture, fault, not_saved, toast
from ..ui.painted_plot import paint_part
from ..ui.saving import ELSEWHERE, ask_save_path, remember_folder, save_folder, save_image, told_path
from ..ui.styles import (
    CONTROL_HEIGHT,
    FONT_CAPTION,
    SPACE_L,
    SPACE_M,
    SPACE_S,
    SPACE_XS,
    text_font,
    theme_manager,
    themed,
)
from ..ui.widgets import empty_note, icon_button, link_button, segmented
from ..utils.saved_settings import saved
from ..utils.sizes import progress_text, size_text
from ..utils.whole_files import whole_file
from ..utils.words import counted
from .cache import _noaa_cache, keep
from .day_axis import SCALE_INSET
from .day_events import clock, station_burst
from .large_view import LEAST_SPECTRUM, LargeView
from .noaa_events import MANY_STATIONS
from .pages import SPECTRA
from .spectra_reading import (
    CONTEXT_SIZE,
    SMALL_HOURS_UNPROVEN,
    Registration,
    _context,
    _lwa_daily,
    _xsp,
    composite_view,
    grey_of,
    learmonth_lane,
    lwa_plot,
    ovsa_lane,
    print_of,
    read_context,
)
from .spectrum_files import SpectrumFile, learmonth_file
from .widgets import ElidedLabel, Tiles, set_source_note, source_note
from .workers import DHSpectraWorker, FileSaver, StoppableThread, expected_sources, is_due, saved_early

logger = logging.getLogger(__name__)

CDAW_PAGE = "https://cdaw.gsfc.nasa.gov/"
NICT_PAGE = "https://solarobs.nict.go.jp/"
NANCAY_PAGE = "https://rsdb.obs-nancay.fr/"
NORP_PAGE = "https://solar.nro.nao.ac.jp/norp/"
EOVSA_PAGE = "https://ovsa.njit.edu/eovsadata/"
LWA_PAGE = "https://ovsa.njit.edu/lwa/portal"
LEARMONTH_PAGE = "https://downloads.sws.bom.gov.au/wdc/wdc_spec/data/learmonth/"
CALLISTO_PAGE = "https://soleil.i4ds.ch/solarradio/"

Source = namedtuple("Source", "key name top bottom scale save_name archive page space span")

# High frequency to low, ground before space. ``top`` and ``bottom`` are what
# the archive's own axis shows at the lane's edges once it is high side up; a
# lane whose plot states its own band goes by that. EOVSA's and OVRO-LWA's here
# are the composite's since 2025.
SOURCES = (
    Source("norp", "NoRP", "200 sfu", "−100 sfu", "1–17 GHz, R+L", "Nobeyama_NORP", "Nobeyama", NORP_PAGE, False, 1),
    Source("eovsa", "EOVSA", "18 GHz", "1.1 GHz", "sfu, log colour", "EOVSA", "EOVSA", EOVSA_PAGE, False, 1),
    Source("yamagawa", "Yamagawa", "9 GHz", "70 MHz", "0–30 dB", "NICT_Yamagawa", "NICT", NICT_PAGE, False, 3),
    Source("hiras", "HiRAS", "", "", "no colour scale", "NICT_HiRAS", "NICT", NICT_PAGE, False, 3),
    Source("orfees", "ORFEES", "1 GHz", "144 MHz", "no colour scale", "Nancay_ORFEES", "Nançay", NANCAY_PAGE, False, 1),
    Source("learmonth", "Learmonth", "180 MHz", "25 MHz", "over channel median", "Learmonth", "BoM", LEARMONTH_PAGE, False, 2),
    Source("lwa", "OVRO-LWA", "85 MHz", "15 MHz", "sfu, log colour", "OVRO_LWA", "OVRO-LWA", LWA_PAGE, False, 1),
    Source("nda", "NDA", "80 MHz", "10 MHz", "no colour scale", "Nancay_NDA", "Nançay", NANCAY_PAGE, False, 1),
    Source("stereo_a", "STEREO-A", "16 MHz", "175 kHz", "no colour scale", "STEREO_A", "CDAW", CDAW_PAGE, True, 2),
    Source("stereo_b", "STEREO-B", "16 MHz", "175 kHz", "no colour scale", "STEREO_B", "CDAW", CDAW_PAGE, True, 2),
    Source("wind", "Wind/WAVES", "14 MHz", "20 kHz", "10²–10⁶ sfu", "WIND_WAVES", "CDAW", CDAW_PAGE, True, 1),
    Source("context", "EOVSA composite", "", "", "", "EOVSA_composite", "EOVSA", EOVSA_PAGE, False, 1),
)
BY_KEY = {source.key: source for source in SOURCES}
# The order of the contact sheet: wide ones lead their row
ORIGINALS_ORDER = (
    "yamagawa", "hiras", "learmonth", "norp", "orfees", "nda", "eovsa", "lwa", "context", "wind", "stereo_a", "stereo_b",
)
NO_LANE = ("context",)  # a whole plot of its own, seen on the sheet only
# Drawn with low frequency up; the stack turns these over, nothing else does
FLIPPED = ("orfees", "nda")

THIN_LANE = CONTROL_HEIGHT - 1  # a lane of one line, with room for its link: nine fit a window 640 px high
LEAST_LANE = 36  # of a lane with an image in a saved stack: the two lines of its gutter
LANE_GAP = 3
GROUND_RULE = 5  # of the row over the lanes in space, its line in the middle
SHEET_GAP = SPACE_S
CAPTION_HEIGHT = 20
GUTTER_LINE = 15  # the name's line in a lane's gutter
STACK_MARGIN = 24  # around a saved stack: half of 24:00, centred on the last tick, lies out here

IDLE, WAITING, READY, NO_FILE, UNREACHABLE = "idle", "waiting", "ready", "no file", "unreachable"
NOT_ALIGNED = "Time axis could not be read"
UNREAD_TIP = (
    "A plot joins the stack only once its time axis has been proved, and these stay as the archive drew them: "
    "click to open. OVRO-LWA's also needs the time table of its FITS, which can come days after the plot."
)
NOT_FETCHED = "Not fetched"
NO_BURSTS = "No bursts listed"
BURSTS_FAILED = "The e-CALLISTO burst list could not be fetched"
IN_LINE = "Will be tried again when the others are in"
SPECTRA_EMPTY = "The dynamic spectra of this day are not fetched"
LANE_TIP = "Click to mark a time, {}, scroll to zoom, double-click or press Enter to open {}. Right-click for more"
TAKES, MOVES = "drag over a part to see only that", "drag to move"  # what a drag does, with all of the day in view or not
LARGE, AS_DATA = "it large", "it in the dynamic spectrum viewer"
OPEN_AS_DATA = "Open in the dynamic spectrum viewer"
DATA_TIP = "The values themselves, not this picture of them: to zoom, clean and measure"
SAVE_STACK_TIP = "Save these lanes as they are here as a PNG, for a paper or a slide"
SAVE_ALL_TIP = "Save every image as the archive sent it, into one folder"
NO_DATA = "The archive's plots show no data for this date"
NOT_READY = "Not in the archive's plots yet: this date is recent, and they can still come"
NOT_YET = "This date is recent, and archives are still adding to it: hours with no data can still come"
NOT_YET_FIGURE = "This date is recent, and archives are still adding to it"  # (nothing comes to a figure)
NO_CURSOR = "The time marked is not shown on this plot: its times could not be proved for this date"
COMPOSITE_INSTEAD = (
    "The composite is shown here, with the time marked: OVRO-LWA's daily plot of this date could not be placed in time"
)
DAY_BOUND = 1000  # hours: no time of a day's plot or list comes near it
_decoding = set()  # threads still at it, which outlive a closed window


def hhmm(hours):
    if not -DAY_BOUND < hours < DAY_BOUND:  # (and not a NaN)
        return "—"
    return clock(hours)


def _wind(grey):
    # Ticks every hour from column 120. JPEG leaves them a pixel's doubt
    if grey.shape != (800, 1600):
        return None
    ticks = np.flatnonzero(grey[722] > 120)
    if len(ticks) != 24 or np.abs(ticks - (120 + np.arange(24) * 1360 / 24)).max() > 1:
        return None
    if (grey[719, 130:1470] > 200).mean() < 0.95:
        return None
    per_hour = 1360 / 24
    return Registration(((121, 1479, 40, 718, 0.5 / per_hour, 1358.5 / per_hour),))


YAMAGAWA_LEFT, YAMAGAWA_HOUR = 378, 450


def _real_hours(grey):
    """The hours of a stitched NICT image with data: the archive's "No DATA"
    strip is white, an hour nothing came for is black."""
    return [
        hour for hour in range(24)
        if 15 < grey[100:500, YAMAGAWA_LEFT + YAMAGAWA_HOUR * hour + 20:YAMAGAWA_LEFT + YAMAGAWA_HOUR * (hour + 1) - 20].mean() < 150
    ]


def _yamagawa(grey):
    if grey.shape != (605, 11178):
        return None
    if (grey[10:550, YAMAGAWA_LEFT - 1] > 200).mean() < 0.95 or (grey[10:550, YAMAGAWA_LEFT - 5] < 60).mean() < 0.9:
        return None
    hours = _real_hours(grey)
    edges = [YAMAGAWA_LEFT + YAMAGAWA_HOUR * hour for hour in hours]
    # each hour's first column is a dark rule, in any hour with data
    if not hours or (grey[10:550, edges] > 60).mean(axis=0).max() > 0.2:
        return None
    if (grey[559, edges[0]:edges[0] + YAMAGAWA_HOUR] < 200).any():
        return None
    runs = []
    for hour in hours:
        if runs and runs[-1][1] == hour:
            runs[-1][1] = hour + 1
        else:
            runs.append([hour, hour + 1])
    # A strip stops short of the hour's edge where the next has no data
    white = grey[10:550].mean(axis=0) > 200
    slices = []
    for a, b in runs:
        left, right = YAMAGAWA_LEFT + YAMAGAWA_HOUR * a, YAMAGAWA_LEFT + YAMAGAWA_HOUR * b
        # (an hour the station left part way through has much more of it)
        strip = np.flatnonzero(~white[left + 1:right - 1])
        if not len(strip):
            continue
        left, right = left + int(strip[0]) + 2, left + 1 + int(strip[-1])
        hour = lambda x: (x - YAMAGAWA_LEFT) / YAMAGAWA_HOUR
        slices.append((left, right, 1, 557, hour(left), hour(right)))
    return Registration(tuple(slices)) if slices else None


NORP_TICKS = [122, 170, 219, 267, 315, 364, 412, 460, 508, 557, 605]  # 22:00 to 08:00, hourly
NORP_MIDNIGHT = "61f53eeaa7c2"  # the label under the 00:00 tick


def _norp(grey):
    if grey.shape != (800, 640):
        return None
    if list(np.flatnonzero(grey[27, 91:613] > 120) + 91) != NORP_TICKS:
        return None
    if (grey[40:340, 90] < 150).any() or (grey[40:340, 613] < 150).any():
        return None
    if print_of(grey[350:364, 196:244]) != NORP_MIDNIGHT:
        return None  # same ticks on another plot's hours
    per_hour = (NORP_TICKS[-1] - NORP_TICKS[0]) / 10
    hour = lambda x: (x - NORP_TICKS[0] - 0.5) / per_hour - 2
    return Registration(((91, 613, 27, 345, hour(91), hour(613)),))


# The time stamp in the title of a STEREO panel, which is the rule in its middle
STEREO_STAMPS = {"5b650894bdce": 0.0, "52f84b9e0a83": 6.5, "fb3927447ee8": 13.0, "1afeedcda900": 19.5}
STEREO_PANELS = (0.0, 6.5, 13.0, 19.5)
STEREO_WIDTH, STEREO_PER_HOUR = 512, 60.14


def _stereo(grey):
    if grey.shape != (512, 2048):
        return None
    slices = []
    for panel, stamp in enumerate(STEREO_PANELS):
        x = STEREO_WIDTH * panel
        if STEREO_STAMPS.get(print_of(grey[12:31, x + 430:x + 486])) != stamp:
            return None
        if (grey[50:460, x + 64:x + 66] < 230).any() or (grey[50:460, x + 244:x + 246] < 230).any():
            return None
        hour = lambda column: stamp - 3 + (column - 65) / STEREO_PER_HOUR
        slices.append((x + 66, x + 486, 44, 467, hour(66), hour(486)))
    return Registration(tuple(slices))


# ORFEES and NDA start at a different time each day, and the only record of it
# is the tick labels. Matplotlib draws one the same to within a mean of 0.78
# per pixel from day to day, against 1.27 for the nearest other label.
NANCAY_LABEL_NAMES = {
    "orfees": ("08:00", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00"),
    "nda": ("08:10", "08:20", "08:30", "08:40", "08:50", "09:00", "09:10", "09:20"),
}
NANCAY_LABEL_LIMIT = 1.0
# Labels closer than a crop's width run into each other's crops, and no one of
# them matches. As a whole run they still do: the right run scored 1.51 against
# 4.01 for the next, on 2021-07-03. Hence a limit, and a margin over the next.
NANCAY_RUN_LIMIT, NANCAY_RUN_MARGIN, NANCAY_RUN_LEAST = 2.0, 2.0, 6
NANCAY_LABEL_SIZE = (40, 74)  # rows 324 to 364, 60 pixels left of the tick to 14 right
NANCAY_LABELS = (  # base85 of the zlib of the crops, in the order above
    'c-rmV2~<_p8UWyT(=;`5L}lgzz63-By9@~;qM~3qKn|qEQ^O%CF!d3lhEEEm(8_SaS0ZJI^g={Ui4}-g3=T;cN+^)bgK(Me@VC$9'
    'TFG;j?f<Oz%>I8V_g>cGU+3(z&pF@u?>Tz|a7X^%@<E(<xHDC3t^f)OWMo&0ljoF)ss4&<A|$%$5MG=h^)18ZQA29~n*a$et8jVR'
    '+5baNT?gpeVtp2o=d_z|WC`T-O=a)%rmp2r6#K-wAnC*kaQA3opBDP4)x2xw6$+3cn*lkG?C%6vXUX5zX72zfj!RM?$nf87x2J67'
    '&Q$Nck~O&8Zw$cl5l%)nMf~j)<Z_-ZS+Z$5wB_%Q=h<QxyV%dTqfjgjsbhz3gKXex>O>=}!HaJ~ndys75MdY1_BrDMt~EMhzQ6j|'
    'fUf{j*xxGx^%g{1__gwEF7=ApN&u@&?PqzSpHl?Sv4fp~+<i-7gX!jUp)VE+zf}D3JZVxBL;t34^rz^XZt}7Y19*S@7hDZg=CrXm'
    'Q98T6^8;BeK=AZ(IO~0hZ*T2a43Oj+00C>D6C#G!b9ci}?O7jIMvT6&+8Lm6UZ9FQ)0M}P+0Tp9)?UzgYK55$v1`B#H#z&cXcn9Z'
    '@jHk*JYMR(n;kns%|$r!Z_tlzY4&_WjI+@yJx3F(@5IQ|ej)bIUm6JHaq>6?d7L~>9_RD8S|pDbX%gW*o**6P7^8$zw8uY`#%6Dq'
    'L^VS)(&L?Tf<Xndh9AOv+$0*>V9CgNWjK!;EG-PxD}fZ(m1bE0yD%O%^F1?3->6S4=)?hJVLYDb7Nkr&&<1kL{rtPD*5j5L!iSR<'
    '#r&DH9`_7}#==<Rzz#Kks&0=jo&^Q-jrWM)@eLMi!N}v}aq>6?#e)!^`-G(fsL^@4)(i@8(|NN?1le1j0C-)t160^dU+Xd2RljU|'
    '1G9eLd~rh!8HT4>iZqu{{yYuO=-7^U6W~dIMxXX2v+B4reIP5U+-M#OpFWz&7HYQ<|H?Tm2WW}zRRr#i>?|1R)XWQe_58)`rFz0N'
    'xHZZp>LdL~zC23yfA#b$EaA~7zJ}bOr!97HuUi?Uo9tvweN`q@66=+JJj0PC?=q^^dOzO<FSwinsOgu;(<jyPMMM3phJD7kv9=aU'
    '-6v$o<LvpWq<Q9-0p_?R0ozb2IJZD&?11<AE_x4|m$ECD>2vF~yT-*tj%}ZDinZ_I;bknxUWbnWiX-?gSZZI8uzeIdhHYb)1&z+H'
    'Dd6)V(L9M1F`fzi-(t`VA5_B{D0n>kT`K3X;~0eNGOOMiJ)aqPsjpJW+YyBZ)(>a`I5*(A!yk=|!yM5%;Yjb(>^0fP)?_dC@aR0H'
    '8fw__7Mn)_1-;&VMV2ed`A8-)IVDD(;xYYW#W_RX*xW`QCy!H5{0}%jeMLg62pm^!8nkAP?y?Sis%krS#@ah>J(lBYDAhd<&=fiN'
    'DrTY1#TT@~W!pV$X$svJ@#krpt0Nn>1i)ivCA)ap>Qus=>9EcB%?C`ELbfEX1K_AWKkU7H1o=u*VWIs=fP+@myc-`@xe5*LV-Iyx'
    'pIjef5W?5s0(stfI-TXq?R^GH-kLFnpX1jc*D;8-PyHmJa@Wq$nNDlIHfmn%&;eo22iQA<7_L59K3n3W!Q9(H6;S1Ge5~TA^?9x<'
    'y3m<B`kWA&sY7V(A65++{dhFr20NSv^X=uoGRG-7C&$?Z`1O9fy03uNWdn~|wHz1vQP_xb;muj|U=+uN?Pl}}%M6f(<G2uq`lr6+'
    'TZ-d&_tj4GNQqgt2pore^C6#z!SPB+4HJjs<F63M$>Zd43JQ$JsXYGMLFMuLAjd;l9#092y9ug#Y<V1tCmPN+v}|RohAfYlcrL9{'
    '+#1H(q!m{lhlXi6Y@_+S^z$$H%j1p0(ZfM=S%4{zmvqau&RpYXY<Zl;8RII=O*qK%IO~(IPl3+YqS{69xaa<4eZ8;o9#<FjeYF2B'
    'F+5&dJt9OTk6&sL$K%H2aZ)sSoPs<~9w(2J$L~av|HgAnh-i;rbJY)U98`e!c=5B#Sg+C9hxfSh<8sy})4vzN<LqCG!9bgZdFb0!'
    '0B$V``}Rv4zdEeP)u3)?ohjO^3GZ<hD)m|yer*2A<4QPag?bG0PJKLojqA{Z*u$gdc9oWZaB)0tU#I{Pg6iX>X!1A(d7L~>9)Bo2'
    'UL}&pFPgpD0ICMG#{u4zOgag8kF#$4ex#lMj{t2*kF)SjJZ>o5%B(_qTm`e!!F$eoVQ7!5VL}=tJ=S+4zCK<ttzvoaQDbue?eW`s'
    'lJVKKqgL_{)N;q;^>4?s&9-IUZM?_3#5iIzk5@tEoh3wjTy{Z}^AUNR6iptdAdnNt3FQA@kgG)k`8kn5erV`|cDCKnATP8V+PxZB'
    'kY6zy#Z1-#_yW1&Wv_yLZj<Mg|9tVm4f3oB18v?5v39tGFOYA0wS;{b5w1dmy!Hp->Ta1ch*BU2`Q*jGUH-iTa<#C{Vr{;}9MSF+'
    '$a4cH4EY!j@@lA&FWQLBLj`j3IC-3cLJW`71D(I4J9?n=_c#6n^+4wt%^k$}2Rc7Bl3iAd@IWW*HQHGx+<zQ}e4rEBrtXH;?<zF~'
    'a?}Hz&?wDKFmN2aqfxs?{10?qwB79*cXhoi1ph#%)nf~p?lw5zKtIrVRN~J*CP~Zj4|IB%pJiQPY#rh_q`hIKWR!i>9+NF%csxJQ'
    '-CC6KRjM^l0EppnS)M58Bl0*YnmkVNCyOr&m7?THGm+~0X5vfHP(OKn)hRcJ>v)f!f8+|lS@)Uvl{;&b$*dSZEETbSnc-E;7)7Qr'
    'T>z!e&E?J`50>a15ajAN?mGJz=D~d${A%LCXXajoE~x4EMm<2JUI%Zc#$#~O?oHwQ@2J0rH8l7Jqgs23N2X9j+@?R)&=N7&f?5HW'
    'Wx=gNs%yuNa3s*q2lO9JPu%R31SNc3@|XF5G}Y)@j|HnA<r>uDuK9q3@RvxFcv_~%d_Zv9whzzs%Dv_T+R4!!X+EI)3Yrh-zJtae'
    'Cy$fIDgJyx^8wvQh%p~fn(xc|ZbKe=KA^@Ih6c_bvbhDOAm;<>h?;SMok^drhrC|M`GB@0sJbAtUkyuwnh!|XU9a6IQ!%xyK+eyp'
    'V(k*T4Ad&*{G1w(tF2=+#bmU{;oE_Auw8ae1dku_N*=8%hR0PeN&0RQ$K%U`ILhPq@OUclj6*^mCy$fI$>Zd43i9}a<#Clr9&ZxK'
    '<EK5m*W^Pk+T-;L28V97eNm3~c-OvXuQEWpw?ZCve$J}}Oc|@gt2!YV<#Dw@-#qJn_D?Pc2*7$A5?(2*jMx1HT9F>_CRF+8ZG7L^'
    '+~sj0!}(EsW7YNWct=}`?LT<#)bHu>TiZMbz9o*wkL=`FpnG`y1lKoF<Z<#id7L~>9;YCWKb#&H=oBx4#}yMKCjl;?Jr3$>ORuTy'
    'bt=;1ENYyhZ9ia((`z5j;{eB=Yh7l?UjJ!;@wmX%^cnD#%RKKwbbTDQE`*z-d(TuuJJRE@V|z$nC+Ft@>v1`(l#KmMxo6~IyvJ)}'
    '8vu&d@=Rv<U-zr<9y{)FzY0&#{VL>f@;G^%JWfF#e@Hzp*8M8+3UNGsQaYeSErQ2uCO^JOvwGP2xMHiM6yRDTKrXgEUTpeCvekIq'
    'x69D=ao8=fiuq#wIDdfUNRQtN7sdwMZk>g^U*$7U)C-H2H6({`L4NUgOZQ5CXwEmac#rycdwZ(&2CioA;qf2;<*u_$9FHH`PW5r}'
    'IC-2rP9CSAAdidfap68zQSMi9^NlQl9DIE|_K9^t(uoz|j;)WkdxZjI$Ywwe*5hikcbM;wOHv@n5LX|s_g={wT<$jp;c;zy1i74N'
    '?~_f_c|BgFNfdV!ilrfS?9gqH%~u~!kdAYVQ9`Ndi%k$=7tQuLW4_`1K9t60Z<j<hLo)k&MWEh-XbZnqo(Afi6U@9jYq(Y#@<czU'
    '2u_ciL_-@a89A>EwDob0!RnaD4VD&$>Xkr>>q@gMfL)mSxS8*nN%}^8VnHVkAPeL1M7JPi+JQEZTkhxIU9}#!%+OqvTNLwW(t6x8'
    '7#a&>jRQLn54?AKeDN$Om~XsC1dng9U<*bbCy$fIDJb}ZhF7_dpy5@1J07gzRkR%kJ-mvR<LKd4e&INBc$K?2E(GuJDm^%k8D6C)'
    '$2o^rA&wKriR0vP@;Jp`JE%T>A3@`*{B}H8<Ev=f13kXVuR)F(U*#^4W5!qM0doHFReFFNGrmd>kn@hO(i7x}@l^=q1aboT-SHDa'
    'FI$r'
)


@lru_cache(maxsize=None)
def _nancay_labels(source):
    crops = zlib.decompress(base64.b85decode("".join(NANCAY_LABELS)))
    crops = np.frombuffer(crops, np.uint8).reshape(-1, *NANCAY_LABEL_SIZE).astype(float)
    first = 0 if source == "orfees" else len(NANCAY_LABEL_NAMES["orfees"])
    return dict(zip(NANCAY_LABEL_NAMES[source], crops[first:]))


def _label_distance(grey, tick, crop):
    """How unlike ``crop`` the label at column ``tick`` is, ``None`` at the edge."""
    if tick - 61 < 0 or tick + 15 > grey.shape[1]:
        return None
    return min(
        np.abs(grey[324 + dy:364 + dy, tick - 60 + dx:tick + 14 + dx].astype(float) - crop).mean()
        for dx, dy in product((-1, 0, 1), (-1, 0, 1))
    )


def _label_minutes(name):
    return int(name[:2]) * 60 + int(name[3:])


def _read_label(grey, tick, labels):
    """The minutes of the day under column tick, None if it is no
    label known exactly."""
    best, name = NANCAY_LABEL_LIMIT, None
    for label, crop in labels.items():
        distance = _label_distance(grey, tick, crop)
        if distance is not None and distance < best:
            best, name = distance, label
    return None if name is None else _label_minutes(name)


def _read_run(grey, ticks, labels):
    """``[(tick's index, minutes)]`` of the one run of labels that fits all the
    ticks together, ``None`` if no run stands out."""
    names = list(labels)
    runs = {}
    for first in range(1 - len(ticks), len(names)):
        pairs = [(i, names[first + i]) for i in range(len(ticks)) if 0 <= first + i < len(names)]
        distances = [_label_distance(grey, int(ticks[i]), labels[name]) for i, name in pairs]
        pairs = [pair for pair, distance in zip(pairs, distances) if distance is not None]
        distances = [distance for distance in distances if distance is not None]
        if len(pairs) >= NANCAY_RUN_LEAST:
            runs[first] = (float(np.mean(distances)), pairs)
    ranked = sorted(runs.values(), key=lambda run: run[0])
    if not ranked or ranked[0][0] > NANCAY_RUN_LIMIT:
        return None
    if len(ranked) > 1 and ranked[1][0] < ranked[0][0] * NANCAY_RUN_MARGIN:
        return None
    return [(i, _label_minutes(name)) for i, name in ranked[0][1]]


def _nancay(source, grey):
    if grey.shape != (400, 800):
        return None
    if (grey[60:310, [100, 720]] >= 100).any() or (grey[[48, 320], 110:710] >= 100).any():
        return None
    ticks = np.flatnonzero(grey[322, 100:] < 128) + 100
    if len(ticks) < 3 or np.ptp(np.diff(ticks)) > 1:
        return None
    labels = _nancay_labels(source)
    read = [(i, _read_label(grey, int(tick), labels)) for i, tick in enumerate(ticks)]
    read = [(i, minutes) for i, minutes in read if minutes is not None]
    if not any(read[k + 2][0] - read[k][0] == 2 for k in range(len(read) - 2)):
        read = _read_run(grey, ticks, labels) or []
    if len(read) < 3:
        return None
    # Every label read must lie on one line, and three must be neighbours
    step = (read[1][1] - read[0][1]) / (read[1][0] - read[0][0])
    if step <= 0 or any(m != read[0][1] + (i - read[0][0]) * step for i, m in read):
        return None
    indices = [i for i, _ in read]
    if not any(i + 1 in indices and i + 2 in indices for i in indices):
        return None
    first, last = read[0], read[-1]
    per_hour = (ticks[last[0]] - ticks[first[0]]) / ((last[1] - first[1]) / 60)
    hour = lambda x: first[1] / 60 + (x - ticks[first[0]] - 0.5) / per_hour
    return Registration(((101, 720, 49, 320, hour(101), hour(720)),))


READERS = {
    "wind": _wind,
    "yamagawa": _yamagawa,
    "norp": _norp,
    "stereo_a": _stereo,
    "stereo_b": _stereo,
    "orfees": partial(_nancay, "orfees"),
    "nda": partial(_nancay, "nda"),
}


def _band_plot(source, reader, grey, day):
    """A lane's plot on the day: its own, or the composite standing in for it."""
    if grey.shape != CONTEXT_SIZE:
        return reader(grey, day)
    read = read_context(grey, day)
    return read[source] if read else None


# These prove their date too, so they need to know it
DATED_READERS = {
    "eovsa": partial(_band_plot, "eovsa", _xsp),
    "lwa": partial(_band_plot, "lwa", _lwa_daily),
    "context": _context,
}


def register(source, image, day=None):
    """How ``image`` of ``source`` lies on the day, ``None`` to refuse. Every
    format is known by its exact size and marks, and anything else refuses:
    older archives can draw the same size differently."""
    if image.isNull():
        return None
    if source in DATED_READERS:
        return DATED_READERS[source](grey_of(image), day)
    reader = READERS.get(source)
    return None if reader is None else reader(grey_of(image))


def _plot_loader():
    """``load(day, kind)`` of cached plots, each decoded once."""
    plots = {}

    def load(day, kind):
        if (day, kind) not in plots:
            path = _noaa_cache.load_spectra(day, kind)
            image = QImage(str(path)).convertToFormat(QImage.Format_RGB32) if path else QImage()
            plots[day, kind] = None if image.isNull() else image
        return plots[day, kind]

    return load


def make_lane(source, path, day):
    """``(image, registration, original)`` of a lane made from several files.
    ``original`` is ``(image, registration)`` of what the archive itself shows
    for the day, for the sheet and the large view. No slices: there is no data,
    the plots say so."""
    if source == "learmonth":
        files = [path, _noaa_cache.load_spectra(day, "learmonth_next")]  # the end of the day is in the next file
        made = learmonth_lane([str(file) for file in files if file], day)
        if made is None:
            return QImage(), None, None
        plot = _noaa_cache.load_spectra(day, "learmonth_plot")
        drawn = QImage(str(plot)).convertToFormat(QImage.Format_RGB32) if plot else QImage()
        return made[0], made[1], (made[0], made[1]) if drawn.isNull() else (drawn, None)
    image = QImage(path).convertToFormat(QImage.Format_RGB32)
    times = _noaa_cache.load_lwa_times if source == "lwa" else None
    if (image.height(), image.width()) == CONTEXT_SIZE:  # the composite, standing in for the plot
        original = (image, composite_view(image, day, _noaa_cache.load_lwa_times))
    else:
        original = (image, lwa_plot(image, day, times) if times else register(source, image, day))
    made = ovsa_lane(source, day, _plot_loader(), times)
    if made is None:  # nothing to go on but the plot, as the archive drew it
        return image, None, original
    return made[0], made[1], original


def sheet_image(source, image, registration):
    """What the contact sheet shows: display only, never saved. NORP's R+L
    panel; Yamagawa without its "No DATA" hours, a thin gap where they were."""
    if source == "norp" and image.size() == QSize(640, 800):
        return image.copy(0, 0, 640, 396)
    if source != "yamagawa" or registration is None:
        return image
    gap = 12
    runs = [(s[0], s[1] - s[0]) for s in registration.slices]
    width = YAMAGAWA_LEFT + sum(run[1] for run in runs) + gap * (len(runs) - 1)
    out = QImage(width, image.height(), QImage.Format_RGB32)
    out.fill(QColor("#ffffff"))  # as the image's own ground
    painter = QPainter(out)
    painter.drawImage(0, 0, image, 0, 0, YAMAGAWA_LEFT, image.height())
    x = YAMAGAWA_LEFT
    for left, run in runs:
        painter.drawImage(x, 0, image, left, 0, run, image.height())
        x += run + gap
    painter.end()
    return out


def kept_hours(registration):
    """``00–09, 22–24 UTC``: the hours a sheet image keeps."""
    return ", ".join(f"{round(s[4]):02d}–{round(s[5]):02d}" for s in registration.slices) + " UTC"


def image_format(path):
    """The file's real format as a suffix: the cache's names do not prove it."""
    if path.endswith(".srs"):
        return "srs"
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    found = bytes(reader.format()).decode().lower()
    return {"jpeg": "jpg"}.get(found, found) or "png"


MADE_LANES = ("eovsa", "lwa", "learmonth")
NICT_LANES = ("yamagawa", "hiras")  # stitched by the hour, which come in over days
ANSWER_SETTLE_DAYS = 30  # an archive's "no file" stands this long after the date, and until then for a day


class SpectrumDecoder(StoppableThread):
    """Decodes one spectrum and reads its axis: Yamagawa's stitched image
    alone is 27 MB."""

    decoded = pyqtSignal(str, str, object, object, object)  # source, path, QImage, Registration, the original

    def __init__(self, source, path, day):
        super().__init__()
        self.source, self.path, self.day = source, path, day

    def run(self):
        # An exception out of a thread takes the application with it
        try:
            if self.source in MADE_LANES:
                self.decoded.emit(self.source, self.path, *make_lane(self.source, self.path, self.day))
                return
            image = QImage(self.path).convertToFormat(QImage.Format_RGB32)
            registration = None
            try:
                if self.source == "context":
                    registration = composite_view(image, self.day, _noaa_cache.load_lwa_times)
                else:
                    registration = register(self.source, image, self.day)
            except Exception:
                logger.exception("The axis of %s could not be read", self.path)
            self.decoded.emit(self.source, self.path, image, registration, None)
        except Exception:
            logger.exception("Could not decode %s", self.path)
            self.decoded.emit(self.source, self.path, QImage(), None, None)


FILE_KINDS = {"srs": "Learmonth levels"}


def load_hidden_lanes():
    return {key for key in saved("solar_activity/hidden_lanes", "").split(",") if key in BY_KEY}


def save_hidden_lanes(keys):
    QSettings("SolarViewer", "SolarViewer").setValue("solar_activity/hidden_lanes", ",".join(sorted(keys)))


def _chip(painter, centre_x, centre_y, text, palette):
    """``text`` on the page's ground, for over the hatching."""
    width = painter.fontMetrics().horizontalAdvance(text) + SPACE_S * 2
    rect = QRectF(centre_x - width / 2, centre_y - 8, width, 16)
    painter.fillRect(rect, QColor(palette["window"]))
    painter.drawText(rect, Qt.AlignCenter, text)


class TimeRow(QWidget):
    """A row of the stack: a gutter, then the window's time column. ``double``: whether a
    double-click goes closer there, or is the row's own matter."""

    marks_focus = True  # (ui.focus_ring lays no ring round it)

    def __init__(self, axis, parent=None, double=True):
        super().__init__(parent)
        self.axis = axis
        self._pointer = None  # where on it that is, while it is over it
        self.setMouseTracking(True)
        axis.shown_on(self, self._time_column, double)
        axis.chosen_changed.connect(self.update)
        themed(self, lambda palette: self.update())

    def has_time(self):
        """Whether position in the column means time here."""
        return True

    def column(self):
        return self.axis.x_of(self.axis.start, self), self.axis.x_of(self.axis.end, self)

    def _time_column(self):
        left, right = self.column()
        return QRectF(left, 0, right - left, self.height()) if self.has_time() else QRectF()

    def told_at(self, hours):
        """What stands beside the pointer at ``hours`` (DayAxis.paint_told): the time alone;
        or None, for nothing."""
        return hours, "", None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        left, right = self.column()
        palette = theme_manager.palette
        self.paint_row(painter, self.width(), self.height(), left, right, self.axis.start, self.axis.end, palette)
        if self.hasFocus():
            painter.setPen(QColor(palette["accent_text"]))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(0, 0, int(left) - SPACE_S, self.height() - 1)
        if self.has_time():
            for hours in self.axis.chosen or ():
                self._paint_time(painter, hours, palette["accent_text"], palette, Qt.DashLine)
            if self.axis.cursor is not None:
                self._paint_time(painter, self.axis.cursor, palette["text_2"], palette)
        part, column = self.axis.moves.part_on(self), self._time_column()
        if part is not None:
            paint_part(painter, palette, column, *(self.axis.x_of(hours, self) for hours in part))
        elif self._pointer is not None and column.contains(QPointF(self._pointer)):
            hours = self.axis.hours_at(self._pointer.x(), self)
            told = self.told_at(min(max(hours, 0.0), self.axis.LAST_MINUTE))
            if told is not None:
                painter.setRenderHint(QPainter.Antialiasing)
                self.axis.paint_told(self, painter, palette, told, self._pointer, 0, self.height())
        painter.end()

    def _paint_time(self, painter, hours, colour, palette, style=Qt.SolidLine):
        """A line down the row at ``hours``. What it lies on can be as dark or as
        light as itself: it has an edge in the window's ground."""
        if not self.axis.start <= hours <= self.axis.end:
            return
        x = self.axis.x_of(hours, self)
        edge = QColor(palette["window"])
        edge.setAlpha(160)
        for pen in (QPen(edge, 3), QPen(QColor(colour), 1, style)):
            painter.setPen(pen)
            painter.drawLine(QPointF(x, 0), QPointF(x, self.height()))

    def clicked(self, point):
        """(DayAxis)"""
        return self.axis.mark_at(point.x(), self)

    def menu_at(self, point):
        """(DayAxis)"""
        if self.has_time():
            self.axis.show_menu(self, point)

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._pointer = event.pos()
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._pointer = None
        self.update()


def paint_cursor(painter, x, height, left, right, palette):
    """The time marked in the saved picture, as 1.4 has it."""
    if left <= x <= right:
        painter.setPen(QPen(QColor(palette["text_2"]), 1))
        painter.drawLine(QPointF(x, 0), QPointF(x, height))


class SpectrumLane(TimeRow):
    """One source on the stack, or the one line that says why it is not."""

    def __init__(self, source, tab, parent=None):
        super().__init__(tab.day_axis, parent, double=False)
        self.source = source
        self.tab = tab
        self.state = IDLE
        self.message, self.reason = NOT_FETCHED, ""
        self.image = self.sheet = self.registration = None
        self.original = self.original_registration = None  # what the large view shows
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.CrossCursor)
        self._explain()
        self.axis.moves.changed.connect(self._explain)
        self.activity = ActivityLabel(parent=self)
        self.activity.hide()

    def has_time(self):
        return self.state == READY and self.registration is not None

    def full(self):
        return self.has_time() and self.registration.shows(self.axis.start, self.axis.end)

    def unread(self):
        """It has a plot whose time axis was not proved: named under the stack."""
        return self.state == READY and self.registration is None

    def set_state(self, state, message="", reason=""):
        """``reason``: what kept its spectrum away, in words, for the tooltip."""
        self.state, self.message, self.reason = state, message, reason
        self.activity.setVisible(state == WAITING)
        if state == WAITING:
            self.activity.start(message)
        else:
            self.activity.stop()
        self._explain()
        self.place_children()
        self.update()

    def set_image(self, image, registration, original=None):
        """``original``: ``(image, registration)`` of the archive's plot, where
        the lane is not that plot."""
        self.image, self.registration = image, registration
        self.original, self.original_registration = original or (image, registration)
        self.sheet = sheet_image(self.source.key, self.original, self.original_registration)
        self.set_state(READY, "" if registration else NOT_ALIGNED)

    def band(self):
        """``(top, bottom, scale)`` of the lane: as its plot states them, if it does."""
        stated = self.registration
        source = self.source
        return (stated and stated.top or source.top, stated and stated.bottom or source.bottom,
                stated and stated.scale or source.scale)

    def _explain(self):
        self.setToolTip(self.tip())

    def tip(self):
        """The band and scale, which a narrow gutter cuts short. On a spectrum
        also what a click does and what its plot says of itself; where none
        came, why not."""
        top, bottom, scale = self.band()
        edges = f"{bottom} to {top}" if top and bottom else ""
        lines = [f"{self.source.name}: {', '.join(part for part in (edges, scale) if part)}"]
        if self.has_time():
            drag = TAKES if self.axis.moves.is_whole() else MOVES
            lines += [LANE_TIP.format(drag, AS_DATA if self.tab.has_data(self.source.key) else LARGE), self.registration.note]
        elif self.state == UNREACHABLE and self.message != IN_LINE:
            lines += [f"{self.reason[:1].upper()}{self.reason[1:]}", "Right-click to ask for this one again"]
        return "\n".join(line for line in lines if line)

    def clear(self):
        self.image = self.sheet = self.registration = None
        self.original = self.original_registration = None
        self.set_state(IDLE, NOT_FETCHED)

    def place_children(self):
        """In the line of the lane's message, which is the middle of its body."""
        left, _right = self.column()
        middle = (self.height() - LANE_GAP) / 2
        self.activity.adjustSize()
        self.activity.move(int(left) + SPACE_S, int(middle - self.activity.height() / 2))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.place_children()

    def open(self):
        if self.tab.has_data(self.source.key):
            self.tab.open_as_data(self.source.key)
        elif self.image is not None:
            self.tab.open_spectrum(self.source.key)

    def mouseDoubleClickEvent(self, event):
        self.open()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.open()
        elif not self.axis.take_key(event):
            super().keyPressEvent(event)

    def menu_at(self, point):
        """(DayAxis)"""
        if self.has_time():
            self.axis.show_menu(self, point, self.tab.menu_of_spectrum(self.source.key))
        elif self.image is not None or self.state == UNREACHABLE:
            self.tab.spectrum_menu(self.source.key, self.mapToGlobal(point))

    def paint_row(self, painter, width, height, left, right, start, end, palette):
        body = QRectF(left, 0, right - left, height - LANE_GAP)
        self.paint_gutter(painter, QRectF(0, 0, left - SPACE_S, body.height()), self._is_tall(height, palette), palette)
        painter.setFont(text_font(FONT_CAPTION))
        if self.has_time():
            self.paint_time(painter, body, start, end, palette)
        elif self.state != WAITING:
            tone = "warning" if self.state == UNREACHABLE else "text_3"
            painter.setPen(QColor(palette[tone]))
            painter.drawText(body.adjusted(SPACE_S, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.message)

    def _is_tall(self, height, palette):
        """Whether there is room for both lines of the gutter: in all the lanes
        or in none, as on the screen some are a pixel taller than others."""
        heights = [height]
        if palette is theme_manager.palette:
            heights += [lane.height() for lane in self.tab.spectrum_lanes.values() if lane.isVisible() and lane.full()]
        return min(heights) - LANE_GAP >= 2 * GUTTER_LINE - 1

    def paint_gutter(self, painter, rect, tall, palette):
        top, bottom, scale = self.band()
        on_screen = palette is theme_manager.palette  # (and not in a saved picture)
        numbers = rect.adjusted(0, 0, SPACE_S - SCALE_INSET, 0) if on_screen else rect
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(QColor(palette["text"]))
        painter.drawText(rect, (Qt.AlignTop if tall else Qt.AlignVCenter) | Qt.AlignLeft, self.source.name)
        if not tall:
            return
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        painter.drawText(numbers, Qt.AlignTop | Qt.AlignRight, top)
        painter.drawText(numbers, Qt.AlignBottom | Qt.AlignRight, bottom)
        room = rect.width()
        if rect.height() < GUTTER_LINE * 3:  # the band's lower edge is on the same line
            room -= painter.fontMetrics().horizontalAdvance(bottom) + SPACE_S
        painter.setFont(text_font(FONT_CAPTION))
        words = painter.fontMetrics().elidedText(scale, Qt.ElideRight, int(room))
        if words == scale or not on_screen:  # (there the tooltip has a longer one)
            painter.drawText(rect.adjusted(0, GUTTER_LINE, 0, 0), Qt.AlignTop | Qt.AlignLeft, words)

    def paint_time(self, painter, body, start, end, palette):
        hatch = QColor(palette["line"])
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(hatch, Qt.BDiagPattern))
        painter.drawRect(body)
        scale = body.width() / (end - start)
        x = lambda hours: body.left() + (hours - start) * scale
        painter.save()
        painter.setClipRect(body)
        flip = self.source.key in FLIPPED
        for left, right, top, bottom, first, last in self.registration.slices:
            a, b = max(first, start), min(last, end)
            if b <= a:
                continue
            per_hour = (right - left) / (last - first)
            part = QRectF(left + (a - first) * per_hour, top, (b - a) * per_hour, bottom - top)
            target = QRectF(x(a), body.top(), x(b) - x(a), body.height())
            if flip:
                painter.save()
                painter.translate(0, 2 * body.top() + body.height())
                painter.scale(1, -1)
                painter.drawImage(target, self.image, part)
                painter.restore()
            else:
                painter.drawImage(target, self.image, part)
        painter.restore()
        painter.setBrush(Qt.NoBrush)
        painter.setPen(hatch)
        painter.drawRect(body)
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        for a, b in self.registration.gaps():
            shown_a, shown_b = max(a, start), min(b, end)
            text = f"No data {hhmm(a)}–{hhmm(b)}"
            if x(shown_b) - x(shown_a) > painter.fontMetrics().horizontalAdvance(text) + SPACE_M * 2:
                _chip(painter, (x(shown_a) + x(shown_b)) / 2, body.center().y(), text, palette)


class GroundRule(TimeRow):
    """The line between the lanes of the ground and the ``lanes`` in space."""

    def __init__(self, axis, lanes):
        super().__init__(axis)
        self.lanes = lanes
        self.setFixedHeight(GROUND_RULE)
        self.setCursor(Qt.CrossCursor)

    def has_time(self):
        return any(lane.has_time() and not lane.isHidden() for lane in self.lanes)

    def told_at(self, hours):
        return None  # (there is no room for it)

    def paint_row(self, painter, width, height, left, right, start, end, palette):
        painter.setPen(QColor(palette["line"]))
        painter.drawLine(0, height // 2, int(right), height // 2)


def label_places(marks, labels, body, metrics):
    """``(rect, label)`` of the labels that fit: where no mark lies under one,
    and clear of the label before it, or a busy day reads as neither."""
    places = []
    reached = body.left()
    for mark, label in zip(marks, labels):
        words = QRectF(mark.right() + SPACE_XS, 0, metrics.horizontalAdvance(label) + SPACE_XS, body.height())
        if words.left() >= reached and words.right() <= body.right() and not any(words.intersects(m) for m in marks):
            places.append((words, label))
            reached = words.right() + SPACE_XS
    return places


class CallistoLane(TimeRow):
    """The day's reported e-CALLISTO bursts, as marks: the network's spectra
    are a station and a quarter of an hour each, so one is fetched on asking."""

    def __init__(self, tab, parent=None):
        super().__init__(tab.day_axis, parent, double=False)
        self.bursts = []  # (start, end, label, stations)
        self.message = NOT_FETCHED  # what the row says with no burst in it
        self.setFixedHeight(THIN_LANE)
        self.tab = tab
        self.setCursor(Qt.CrossCursor)
        # In the tab's footer: on a busy day the marks fill the lane
        self.link = link_button("Get e-CALLISTO spectra…", tab.open_radio_downloader, flush=True)
        self.link.setToolTip("The spectra of its stations at the time marked, as files")
        self.link.hide()

    def set_bursts(self, bursts, message=NO_BURSTS):
        self.bursts, self.message = [], message
        for burst in bursts:
            if burst.span is None:
                logger.info("e-CALLISTO burst without a time range: %s", burst)
                continue
            self.bursts.append(station_burst(burst))
        self.update()

    def burst_at(self, x):
        """The burst nearest to column ``x``, if one is close."""
        near = [(abs(self.axis.x_of(b[0], self) - x), index) for index, b in enumerate(self.bursts)]
        distance, index = min(near, default=(None, None))
        return None if index is None or distance >= 80 else self.bursts[index]

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            burst = self.burst_at(event.x())
            tip = ""
            if burst:
                tip = f"{burst[3]}\nDouble-click for a station's spectrum" if burst[3] else MANY_STATIONS
            QToolTip.showText(event.globalPos(), tip, self)
            return True
        return super().event(event)

    def mouseDoubleClickEvent(self, event):
        burst = self.burst_at(event.x())
        if burst:
            self.tab.show_callisto_spectrum(burst)

    def menu_at(self, point):
        """(DayAxis)"""
        menu, burst = QMenu(self), self.burst_at(point.x())
        if burst:
            menu.addAction(f"Show spectrum of the burst at {hhmm(burst[0])}", lambda: self.tab.show_callisto_spectrum(burst))
        self.axis.show_menu(self, point, menu)

    def paint_row(self, painter, width, height, left, right, start, end, palette):
        body = QRectF(left, 0, right - left, height - LANE_GAP)
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        painter.setPen(QColor(palette["text"]))
        painter.drawText(QRectF(0, 0, left, body.height()), Qt.AlignVCenter | Qt.AlignLeft, "e-CALLISTO")
        painter.setFont(text_font(FONT_CAPTION))
        if not self.bursts:
            painter.setPen(QColor(palette["warning" if self.message == BURSTS_FAILED else "text_3"]))
            painter.drawText(body.adjusted(SPACE_S, 0, 0, 0), Qt.AlignVCenter | Qt.AlignLeft, self.message)
            return
        scale = body.width() / (end - start)
        painter.save()
        painter.setClipRect(body)
        shown = sorted(b for b in self.bursts if b[1] >= start and b[0] <= end)
        marks = [
            QRectF(body.left() + (first - start) * scale, SPACE_XS, max(3, (last - first) * scale), body.height() - SPACE_S)
            for first, last, _label, _stations in shown
        ]
        for mark in marks:
            painter.fillRect(mark, QColor(palette["curve"]))
        painter.setPen(QColor(palette["text"]))
        for words, label in label_places(marks, [burst[2] for burst in shown], body, painter.fontMetrics()):
            painter.drawText(words, Qt.AlignVCenter, label)
        painter.restore()


class SheetWell(QFrame):
    """An image fitted to the black well: nothing depends on a guess of the
    width, as the scaling is done here at the size there is."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ImageWell")
        self.image = self._scaled = None

    def set_image(self, image):
        self.image, self._scaled = image, None
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.image is None:
            return
        size = self.image.size().scaled(self.size(), Qt.KeepAspectRatio)
        if size.isEmpty():
            return
        if self._scaled is None or self._scaled.size() != size:
            self._scaled = self.image.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        painter = QPainter(self)
        painter.drawImage((self.width() - size.width()) // 2, (self.height() - size.height()) // 2, self._scaled)
        painter.end()


class SpectrumTile(QWidget):
    """One archive image of the contact sheet, with its name and band."""

    def __init__(self, source, tab, parent=None):
        super().__init__(parent)
        self.source = source
        self.tab = tab
        self.setCursor(Qt.PointingHandCursor)
        whose = f"{source.name}, a spacecraft" if source.space else source.name
        self.setToolTip(f"{whose}\nClick to open it large, right-click for more")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        caption = QHBoxLayout()
        caption.setSpacing(SPACE_S)
        self.name = name = ElidedLabel(source.name)  # whole if it can be, and never clipped
        name.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)  # the band gives way first
        name.setMinimumWidth(1)
        name.setFont(text_font(FONT_CAPTION, "medium"))
        name.setFixedHeight(CAPTION_HEIGHT)  # the sheet counts on this for the well's aspect
        caption.addWidget(name, 0)
        self.band = ElidedLabel()  # the name stays whole, the band gives way
        self.band.setObjectName("Caption")
        self.band.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        caption.addWidget(self.band, 1)
        layout.addLayout(caption)
        self.well = SheetWell(self)
        layout.addWidget(self.well, 1)
        self.activity = ActivityLabel(parent=self.well)
        self.activity.hide()

    def aspect(self):
        image = self.well.image
        if image is not None and not image.isNull():
            return image.width() / image.height()
        return 9.0 if self.source.span == 3 else self.source.span * 2.0

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.activity.adjustSize()
        self.activity.move(SPACE_S, SPACE_S)

    def open(self):
        self.tab.open_spectrum(self.source.key)

    def ask(self, place):
        """What else can be done with it, at ``place`` on the screen."""
        self.tab.spectrum_menu(self.source.key, place)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.well.image is not None:
            self.open()

    def contextMenuEvent(self, event):
        if self.well.image is not None:
            self.ask(event.globalPos())


class ContactSheet(Tiles):
    """The archives' images in columns, those from space after those from the
    ground. Everything scales together until it fits, so the columns stay
    aligned with no scroll bar, and there are as many columns as give the
    largest tiles: a wide window has room for more, side by side."""

    COLUMNS = (3, 4, 5, 6, 7, 8)
    SHARED_FROM = 6  # columns: from here a wide image gives half its row to others

    def __init__(self, tiles, parent=None):
        super().__init__(parent)
        self.tiles = tiles
        self.setAccessibleName("Dynamic spectra as published")
        for tile in tiles.values():
            tile.setParent(self)

    def shown(self):
        tiles = [self.tiles[key] for key in ORIGINALS_ORDER]
        return [tile for tile in tiles if tile.isVisibleTo(self) and tile.well.image is not None]

    @staticmethod
    def _span(tile, columns):
        """Columns of ``tile``: a span of 3 is the whole row, or half of it
        where there are the columns to share it with."""
        if tile.source.span != 3:
            return tile.source.span
        return columns if columns < ContactSheet.SHARED_FROM else columns // 2

    def _rows(self, columns):
        """What is shown, in rows of ``columns``."""
        rows, free = [], 0
        for key in ORIGINALS_ORDER:
            tile = self.tiles[key]
            if tile.isVisibleTo(self):
                span = self._span(tile, columns)
                if span > free:
                    rows.append([])
                    free = columns
                rows[-1].append(tile)
                free -= span
        return rows

    @staticmethod
    def _height(row, width, columns):
        """Of the images in ``row``. A 2:1 column sets it unless the row is
        one wide image, which has an aspect of its own."""
        if len(row) == 1 and row[0].source.span == 3 and columns < ContactSheet.SHARED_FROM:
            return width / row[0].aspect()
        return (width - (columns - 1) * SHEET_GAP) / (2 * columns)

    def _fit(self, columns):
        """``(width, rows)`` of the sheet at ``columns``."""
        rows, width = self._rows(columns), self.width()
        room = self.height() - len(rows) * (CAPTION_HEIGHT + SHEET_GAP)
        needed = sum(self._height(row, width, columns) for row in rows)
        if needed > room:
            width *= room / needed
        return max(int(width), 120), rows

    def arrange(self):
        fits = {columns: self._fit(columns) for columns in self.COLUMNS}
        columns = max(fits, key=lambda c: (fits[c][0] - (c - 1) * SHEET_GAP) / c)
        width, rows = fits[columns]
        y = 0
        step = (width + SHEET_GAP) / columns  # from one column to the next
        for row in rows:
            height = int(self._height(row, width, columns)) + CAPTION_HEIGHT
            at = 0
            for tile in row:
                left, at = round(at * step), at + self._span(tile, columns)
                tile.setGeometry(left, y, round(at * step) - SHEET_GAP - left, height)
            y += height + SHEET_GAP
        self.keys_moved.emit()  # (the tile they are at was)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.arrange()


class SpectrumViewer(LargeView):
    """The radio spectra large, one window for them all: the archive's image,
    untouched, with the time marked drawn through its registration, which is also
    the check by eye that the alignment is right."""

    least = LEAST_SPECTRUM

    def __init__(self, tab):
        super().__init__(tab, "activity_spectrum")
        self.tab = tab
        self.key = None
        for icon, name, keys, by in (
            ("chevron-left", "The spectrum before", "Left", -1), ("chevron-right", "The next spectrum", "Right", 1),
        ):
            self.head.add_lead(icon_button(icon, f"{name} ({keys})", partial(self.step, by)))
            QShortcut(QKeySequence(keys), self, partial(self.step, by))
        self.data_btn = self.add_step(OPEN_AS_DATA, lambda: self.tab.open_as_data(self.key), main=True)
        self.data_btn.setToolTip(DATA_TIP)
        self.view.told_at = self.time_text_at
        tab.day_axis.cursor_changed.connect(self.show_marker)

    def time_text_at(self, x, y):
        """What stands beside the pointer at that pixel of the picture: the time, if it is on a
        plot whose times are known."""
        registration = self.shown()[1] if self.key is not None else None
        hours = None if registration is None else registration.hours_at(x, y)
        return "" if hours is None else f"{self.tab.day_axis.time_text(hours)} UTC"

    def show_source(self, key):
        lane = self.tab.spectrum_lanes[key]
        self.key = key
        name, day = lane.source.name, str(self.tab._spectra_date or "")
        self.show_name(", ".join(filter(None, (name, day))))
        self.set_subject(" · ".join(filter(None, (name, self.tab._tile_band(lane), day))))
        self.data_btn.setVisible(self.tab.has_data(key))
        self.show_picture(self.shown()[0])
        self.show_marker()

    def save(self):
        self.tab.save_spectra_image(self.key, self)

    def shown(self):
        """``(image, registration, note)`` of the source on show. OVRO-LWA's
        plot can fail where the composite's panel is proved, whose time the
        cursor can then be on; if that fails too, the plot says it has none."""
        lane = self.tab.spectrum_lanes[self.key]
        registration = lane.original_registration
        if self.key != "lwa" or registration is not None:
            return lane.original, registration, registration.note if registration else ""
        composite = self.tab.spectrum_lanes["context"]
        drawn = composite.original_registration
        if composite.original is not None and drawn is not None and len(drawn.panels) == 2:
            return composite.original, drawn, " · ".join(filter(None, (COMPOSITE_INSTEAD, drawn.note)))
        return lane.original, None, NO_CURSOR

    def show_marker(self):
        """The time marked, and in words what has to be known of the picture."""
        if self.key is None:
            return
        _image, registration, note = self.shown()
        axis = self.tab.day_axis
        marks = [] if registration is None or axis.cursor is None else registration.marks(axis.cursor)
        self.view.set_marks(marks)
        line = f"The line is at {axis.cursor_text()} UTC, the time marked" if marks else ""
        if not marks and registration is not None and axis.cursor is not None:
            line = f"{axis.cursor_text()} UTC, the time marked, is not in this picture"
        self.note.setText(" · ".join(filter(None, (line, note))))

    def step(self, by):
        """To the next image in frequency order, round and round."""
        keys = [s.key for s in SOURCES if self.tab.spectrum_lanes[s.key].image is not None]
        if self.key in keys and len(keys) > 1:
            self.show_source(keys[(keys.index(self.key) + by) % len(keys)])


class RadioSpectraTabMixin:
    """Builds the page Dynamic spectra and fills it as spectra arrive.

    Mixed into :class:`NOAAEventsViewer`; relies on its attributes via ``self``:
    ``_jobs``, ``_miss``, ``begin_job``, ``day_axis``, ``dh_worker``, ``end_job``,
    ``image``, ``pages``, ``say``, ``selected_date``, ``shown_date``, ``update_job``.
    """

    def _create_radio_spectra_tab(self, tab):
        self._spectra_paths = {}
        self._spectra_wanted = {}  # the days whose spectra were asked for, to the end or till somebody pressed Stop, and when
        self._spectrum_file = None  # what is being written for the dynamic spectrum viewer
        self._spectrum_viewer = None
        self._lanes_coming = set()  # the sources of a date that is decoding, which keep the lanes' heights
        self._spectra_again = {}  # source -> what its lane said: to be tried again after the fetch under way
        self._lanes_hidden = load_hidden_lanes()
        self._fits_saver = None
        self._callisto_view = None
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, SPACE_L, 0)
        layout.setSpacing(SPACE_S)

        offers = QWidget()
        top = QHBoxLayout(offers)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(SPACE_S)
        self.aligned_btn = QPushButton("One time axis")
        self.originals_btn = QPushButton("As published")
        self.aligned_btn.setToolTip("All in line with the day above, by the axes read from each picture")
        self.originals_btn.setToolTip("The archives' own pictures, axes and all")
        views = QButtonGroup(tab)
        for button in (self.aligned_btn, self.originals_btn):
            button.setCheckable(True)
            views.addButton(button)
            button.clicked.connect(self._show_spectra_page)
        self.aligned_btn.setChecked(True)
        top.addWidget(segmented([self.aligned_btn, self.originals_btn]))
        self.lanes_btn = QPushButton("Observatories…")
        self.lanes_btn.clicked.connect(self._lanes_menu)
        top.addWidget(self.lanes_btn)
        self.save_stack_btn = QPushButton("Save picture…")
        self.save_stack_btn.clicked.connect(self.save_spectra_stack)
        top.addWidget(self.save_stack_btn)
        self.save_all_btn = QPushButton("Save all…")
        self.save_all_btn.clicked.connect(self.save_all_spectra)
        top.addWidget(self.save_all_btn)
        self.pages.give(SPECTRA, offers)

        self.spectra_pages = QStackedWidget()
        layout.addWidget(self.spectra_pages, 1)
        self.spectra_empty = empty_note(SPECTRA_EMPTY)
        self.spectra_pages.addWidget(self.spectra_empty)

        self.spectra_stack = QWidget()
        self.spectra_pages.addWidget(self.spectra_stack)
        self.spectra_stack_layout = QVBoxLayout(self.spectra_stack)
        self.spectra_stack_layout.setContentsMargins(0, 0, 0, 0)
        self.spectra_stack_layout.setSpacing(0)
        self.spectrum_lanes = {}
        for source in SOURCES:
            lane = SpectrumLane(source, self)
            self.spectrum_lanes[source.key] = lane
            self.spectra_stack_layout.addWidget(lane)
        in_space = [lane for lane in self.spectrum_lanes.values() if lane.source.space]
        self.ground_rule = GroundRule(self.day_axis, in_space)
        self.spectra_stack_layout.insertWidget(self.spectra_stack_layout.indexOf(in_space[0]), self.ground_rule)
        self.callisto_lane = CallistoLane(self)
        self.callisto_lane.hide()
        self.spectra_stack_layout.addWidget(self.callisto_lane)
        self.spectra_stack_layout.addStretch(0)

        self.spectrum_tiles = {source.key: SpectrumTile(source, self) for source in SOURCES}
        self.contact_sheet = ContactSheet(self.spectrum_tiles)
        self.spectra_pages.addWidget(self.contact_sheet)

        self.spectra_note = source_note("")
        self.spectra_note.setOpenExternalLinks(False)
        self.spectra_note.setWordWrap(True)
        self.spectra_note.linkActivated.connect(self.open_spectrum)
        layout.addWidget(self.spectra_note)
        footer = QHBoxLayout()
        footer.setSpacing(SPACE_M)
        footer.addWidget(self.callisto_lane.link)
        credits_label = source_note(
            'Data: <a href="https://cdaw.gsfc.nasa.gov/">CDAW NASA</a>, '
            '<a href="https://solar.nro.nao.ac.jp/norp/">NoRP</a>, '
            '<a href="https://rsdb.obs-nancay.fr/">Nançay</a>, '
            f'<a href="{NICT_PAGE}">NICT</a>, '
            f'<a href="{EOVSA_PAGE}">EOVSA</a>, '
            f'<a href="{LWA_PAGE}">OVRO-LWA</a>, '
            f'<a href="{LEARMONTH_PAGE}">BoM Learmonth</a>, '
            f'<a href="{CALLISTO_PAGE}">e-CALLISTO</a>'
        )
        credits_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        credits_label.setWordWrap(True)  # a long list of archives must not widen the window
        footer.addWidget(credits_label, 1)
        layout.addLayout(footer)

        self.day_axis.window_changed.connect(self._on_spectra_window)
        self.day_axis.moves.rested.connect(self._arrange_spectra)
        self.day_axis.cursor_changed.connect(self._update_rows)
        self.day_axis.column_changed.connect(self._on_spectra_column)
        self._arrange_spectra()

    # ------------------------------------------------------------------ states

    def _rows(self):
        items = (self.spectra_stack_layout.itemAt(place) for place in range(self.spectra_stack_layout.count()))
        return [item.widget() for item in items if item.widget() is not None]

    def _lanes_menu(self):
        """The sources of this date to have on the stack; all of them to begin
        with. What is taken off stays on the sheet."""
        menu = QMenu(self)
        for key in self._spectra_keys():
            if key not in NO_LANE:
                action = menu.addAction(BY_KEY[key].name, partial(self._toggle_lane, key))
                action.setCheckable(True)
                action.setChecked(key not in self._lanes_hidden)
        menu.exec_(self.lanes_btn.mapToGlobal(self.lanes_btn.rect().bottomLeft()))

    def _toggle_lane(self, key):
        self._lanes_hidden ^= {key}
        save_hidden_lanes(self._lanes_hidden)
        self._arrange_spectra()

    def _update_rows(self):
        for row in self._rows():
            row.update()

    def _on_spectra_window(self):
        if not self.day_axis.moves.moving:  # (while it moves the lanes stay as they are, and take their places as it rests)
            self._arrange_spectra()
        self._update_rows()

    def _on_spectra_column(self):
        for lane in self.spectrum_lanes.values():
            lane.place_children()
        self._update_rows()

    def _spectra_keys(self):
        """The sources that can exist for the date on show."""
        day = self._spectra_date or self.day_axis.day
        return expected_sources(day) if day else [s.key for s in SOURCES if s.key not in ("hiras", "stereo_b")]

    def _arrange_spectra(self):
        """Who is on the stack and how tall: a lane with nothing in the window
        gives up its height."""
        keys = self._spectra_keys()
        in_space = False
        # The least height of all of them, and of the bursts under them: a zoom
        # leaves that of the window alone
        least = THIN_LANE
        for source in SOURCES:
            lane = self.spectrum_lanes[source.key]
            exists = source.key in keys
            shown = exists and self._on_stack(source.key) and not lane.unread()
            lane.setVisible(shown)
            in_space = in_space or shown and source.space
            if shown:
                least += THIN_LANE
            if self._lanes_coming or not shown:
                pass  # they change once, when all of them are in
            elif lane.full():
                lane.setMinimumHeight(THIN_LANE)
                lane.setMaximumHeight(16777215)
                self.spectra_stack_layout.setStretchFactor(lane, 1)
            else:
                lane.setFixedHeight(THIN_LANE)
                self.spectra_stack_layout.setStretchFactor(lane, 0)
            tile = self.spectrum_tiles[source.key]
            tile.band.setText(self._tile_band(lane))
            tile.setVisible(exists and (lane.original is not None or lane.state == WAITING))
            tile.well.set_image(lane.sheet)
            tile.activity.setVisible(lane.state == WAITING)
            if lane.state == WAITING:
                tile.activity.start(lane.message)
                tile.activity.adjustSize()
        self.ground_rule.setVisible(in_space)
        least += GROUND_RULE if in_space else 0
        # (the empty page has no lanes to make room for)
        self.spectra_stack.setMinimumHeight(least if self._any_lane_in_use() else 0)
        self._say_spectra_notes()
        self.contact_sheet.arrange()
        self.save_all_btn.setEnabled(bool(self._spectra_paths))
        self.save_all_btn.setToolTip(SAVE_ALL_TIP if self._spectra_paths else "There are no spectra to save yet")
        self._show_spectra_page()

    def _say_spectra_notes(self):
        """How to read what is on show, and what is not to be seen there."""
        keys = self._spectra_keys()
        on_sheet = self.originals_btn.isChecked()  # every image has its tile there: only what a plot hides is said
        notes = []
        if self._any_lane_in_use():
            notes.append(self._what_is_on_sheet(keys) if on_sheet else "High frequency at the top of each lane")
        # Why a lane that other dates have is not on this stack
        gone = [key for key in ("stereo_a", "stereo_b") if key not in keys and key not in self._lanes_hidden]
        if gone and not on_sheet and self._any_lane_in_use():
            notes.append("STEREO-B ended in 2014" if "stereo_a" in keys else "STEREO began in 2006")
        notes += [
            lane.registration.note for key, lane in self.spectrum_lanes.items()
            if lane.registration and lane.registration.note and (on_sheet or self._on_stack(key))
        ]
        day = self._spectra_date
        if not on_sheet and day and still_growing(day) and any(
            lane.has_time() and lane.registration.gaps()
            for key, lane in self.spectrum_lanes.items() if key in NICT_LANES and self._on_stack(key)
        ):
            notes.append(NOT_YET)
        unread = [
            f'<a href="{key}">{lane.source.name}</a>' for key, lane in self.spectrum_lanes.items()
            if lane.unread() and key in keys and self._on_stack(key)
        ]
        if unread and not on_sheet:
            notes.insert(1, f"Not on the time axis: {', '.join(unread)}")
        set_source_note(self.spectra_note, " · ".join(dict.fromkeys(notes)))
        self.spectra_note.setToolTip(UNREAD_TIP if unread and not on_sheet else "")
        self.spectra_note.setVisible(bool(notes))

    def _what_is_on_sheet(self, keys):
        """How many of the pictures there can be are here, and whose are not."""
        lanes = [self.spectrum_lanes[key] for key in keys]
        text = f"{sum(lane.original is not None for lane in lanes)} of {len(lanes)} pictures, as the archives drew them"
        missing = [lane.source.name for lane in lanes if lane.state in (NO_FILE, UNREACHABLE)]
        return f"{text} · nothing from {', '.join(missing)}" if missing else text

    def _on_stack(self, key):
        """Whether the source has a lane at all, and one not taken off the stack."""
        return key not in NO_LANE and key not in self._lanes_hidden

    def _any_lane_in_use(self):
        return any(lane.state != IDLE for lane in self.spectrum_lanes.values())

    def _tile_band(self, lane):
        source = lane.source
        top, bottom, scale = lane.band()
        drawn = lane.original_registration
        if drawn is not None and drawn.top:  # the sheet shows the plot, which can have a wider band
            top, bottom = drawn.top, drawn.bottom
        band = scale if source.key == "norp" else f"{bottom}–{top}" if top else ""
        if bottom.split()[-1:] == top.split()[-1:] and source.key != "norp":
            band = band.replace(f" {top.split()[-1]}–", "–", 1) if top else band
        if source.key == "yamagawa" and lane.registration is not None:
            band += f" · {kept_hours(lane.registration)}"
        return band

    def _show_spectra_page(self):
        self._say_spectra_notes()
        self.pages.offer(SPECTRA, bool(self._any_lane_in_use() or self._lanes_coming or self.on_its_way()))
        if not self._any_lane_in_use():
            page = self.spectra_empty
        else:
            page = self.contact_sheet if self.originals_btn.isChecked() else self.spectra_stack
        self.spectra_pages.setCurrentWidget(page)
        self.lanes_btn.setEnabled(page is not self.contact_sheet)
        self.lanes_btn.setToolTip(
            "Which observatories have a lane" if self.lanes_btn.isEnabled()
            else "Which observatories have a lane under One time axis. Here are the pictures of all"
        )
        self.save_stack_btn.setEnabled(
            page is self.spectra_stack
            and any(lane.has_time() and self._on_stack(key) for key, lane in self.spectrum_lanes.items())
        )
        self.save_stack_btn.setToolTip(
            SAVE_STACK_TIP if self.save_stack_btn.isEnabled()
            else "The lanes under One time axis are saved as a picture" if page is self.contact_sheet
            else "There are no lanes with a spectrum to save"
        )

    def clear_dh_spectra_ui(self, keep_viewer=False):
        """Back to no spectra at all."""
        if not keep_viewer:
            self._lanes_coming = set()
        self._spectra_again = {}
        self._spectra_paths = {}
        self.spectra_empty.setText(SPECTRA_EMPTY)
        for lane in self.spectrum_lanes.values():
            lane.clear()
        if self._spectrum_viewer is not None and not keep_viewer:
            self._spectrum_viewer.close()
        self._arrange_spectra()

    def display_ecallisto_bursts(self, bursts, fetched=True):
        """The bursts reported for the date. ``None``: the list could not be
        had, or, not ``fetched``, was not asked for."""
        if bursts is None:
            message = BURSTS_FAILED if fetched else NOT_FETCHED
        else:
            message = bursts.said if isinstance(bursts, NotCovered) else NO_BURSTS
        self.callisto_lane.set_bursts(bursts or [], message)
        self.callisto_lane.show()
        self.callisto_lane.link.show()

    # ---------------------------------------------------------------- fetching

    def fetch_dh_spectra(self, day=None, only_cached=False, sources=None):
        """The spectra of ``day`` (the selected date if ``None``). With
        ``only_cached`` no request is made. ``sources`` limits it to those, for
        Try again."""
        if day is None:
            day = self.selected_date()
            if day is None:
                return
        if sources is None:
            # A Try again pressed while the lists were on their way: this asks for
            # its source as well, or its source is of the date before
            self.stop_dh_spectra()
        elif self.dh_worker and self.dh_worker.isRunning():
            return
        if only_cached:
            self._show_cached_spectra(day)
            return

        keys = [key for key in expected_sources(day) if sources is None or key in sources]
        # What is on show of this day stays until it is in once more
        shown = {key for key in keys if day == self._spectra_date and self.spectrum_lanes[key].state == READY}
        self._spectra_date = day
        self._spectra_wanted[day] = time.time()
        self._lanes_coming = set()
        if sources is None:
            self._spectra_again = {}
            self._spectra_paths = {key: path for key, path in self._spectra_paths.items() if key in shown}
        for key, lane in self.spectrum_lanes.items():
            if key in shown or key not in keys and sources is not None:
                continue
            self._spectra_paths.pop(key, None)
            lane.clear()
            if key in keys:
                lane.set_state(WAITING, "Waiting…")
        self._arrange_spectra()
        if self._missing.get("spectra"):
            self._tell_unreachable()  # (no longer of those that are asked again)

        self.dh_worker = DHSpectraWorker(datetime(day.year, day.month, day.day, 12, 0, 0), sources=sources)
        self.dh_worker.progress.connect(self.on_dh_spectra_progress)
        self.dh_worker.result_ready.connect(self.on_dh_partial_ready)
        self.dh_worker.source_failed.connect(self.on_dh_source_failed)
        self.dh_worker.source_ended.connect(self.on_dh_source_ended)
        self.dh_worker.sources_done.connect(self.on_dh_sources_done)
        self.dh_worker.done.connect(self.on_dh_spectra_ready)
        self.begin_job("spectra", "Fetching spectra…", self.cancel_dh_spectra)
        self.dh_worker.start()

    def try_spectrum_again(self, source):
        """Ask for one source once more: at once, or after the fetch under way,
        as the archives are asked in one job at a time."""
        if "spectra" not in self._jobs:
            self.fetch_dh_spectra(self._spectra_date, sources=[source])
            return
        lane = self.spectrum_lanes[source]
        self._spectra_again[source] = lane.message, lane.reason
        lane.set_state(UNREACHABLE, IN_LINE)

    def want_spectra(self):
        """Their page is looked at: what is not here of the day on show, or can
        be fuller now, is asked for, once for as long as the window is open, or
        once in a while if the day can still grow. (A day whose lists are on their
        way has them asked for after those.)"""
        day = self._spectra_date
        if day is None or day != self.shown_date or not is_due(self._spectra_wanted.get(day), day) or {"fetch", "spectra"} & set(self._jobs):
            return
        self._spectra_wanted[day] = time.time()
        lacking = {IDLE, NO_FILE, UNREACHABLE} if still_growing(day) else {IDLE}
        keys = [
            key for key in expected_sources(day)
            if self.spectrum_lanes[key].state in lacking or saved_early(self._spectra_paths.get(key, ""), day)
        ]
        if keys and day <= utc_today():
            self.fetch_dh_spectra(day, sources=keys)

    def _show_cached_spectra(self, day):
        """What the cache holds for ``day``, and no request. The large view
        stays open and goes over to the date when it is in."""
        paths = {key: _noaa_cache.load_spectra_or_context(day, key) for key in expected_sources(day)}
        self._lanes_coming = {key for key, path in paths.items() if path}
        self.clear_dh_spectra_ui(keep_viewer=True)
        self._spectra_date = day
        for key in self._lanes_coming:
            self._spectra_paths[key] = str(paths[key])
            self.spectrum_lanes[key].set_state(WAITING, "Loading…")
            self._decode_spectrum(key, str(paths[key]))
        for key in _noaa_cache.load_no_file_answers(day, ANSWER_SETTLE_DAYS):
            if key in paths and not paths[key]:
                self.spectrum_lanes[key].set_state(NO_FILE, self._no_file_text(key))
        self._arrange_spectra()
        if not self._lanes_coming:
            self._viewer_to_date()

    def _viewer_to_date(self):
        """The large view shows its source on the date now in, or says why it closes."""
        viewer = self._spectrum_viewer
        if viewer is None or not viewer.isVisible():
            return
        lane = self.spectrum_lanes[viewer.key]
        if lane.image is not None:
            viewer.show_source(viewer.key)
        else:
            viewer.close()
            self.say(f"The large view closed: no {lane.source.name} spectrum here for {self._spectra_date}")

    def _decode_spectrum(self, source, path):
        decoder = SpectrumDecoder(source, path, self._spectra_date)
        decoder.decoded.connect(self._on_spectrum_decoded)
        decoder.finished.connect(lambda: _decoding.discard(decoder))
        _decoding.add(decoder)
        decoder.start()

    def _on_spectrum_decoded(self, source, path, image, registration, original=None):
        if self._spectra_paths.get(source) != path:
            return  # another date's by now
        lane = self.spectrum_lanes[source]
        if image.isNull() and registration is not None:
            self._spectra_paths.pop(source)
            lane.set_state(NO_FILE, self._absent_text(source, NO_DATA))
        elif image.isNull():
            self._spectra_paths.pop(source)
            lane.set_state(UNREACHABLE, f"The {lane.source.name} file could not be read")
            if "spectra" not in self._jobs:
                self._tell_unreachable()
        else:
            lane.set_image(image, registration, original)
        last = source in self._lanes_coming and len(self._lanes_coming) == 1
        self._lanes_coming.discard(source)
        self._arrange_spectra()
        viewer = self._spectrum_viewer
        if source == "context" and viewer is not None and viewer.isVisible() and viewer.key == "lwa":
            viewer.show_source("lwa")  # it can stand in for the plot
        if last:
            self.spectra_stack_layout.activate()  # all of it at once, not a size at a time
            self._viewer_to_date()

    def stop_dh_spectra(self):
        """Stop a running fetch, if any, nothing more said about it. True if
        there was one."""
        if self.dh_worker is None:
            return False
        abandon(self.dh_worker)  # (its last word can still be in the queue with its thread gone)
        self.dh_worker = None
        self._spectra_wanted.pop(self._spectra_date, None)  # (cut short: asked for again when they are looked at)
        self.end_job("spectra")
        for key, lane in self.spectrum_lanes.items():
            if lane.state == WAITING and key not in self._spectra_paths:
                lane.set_state(IDLE, NOT_FETCHED)
        again, self._spectra_again = self._spectra_again, {}
        for key, (message, reason) in again.items():
            self.spectrum_lanes[key].set_state(UNREACHABLE, message, reason)
        self._arrange_spectra()
        return True

    def cancel_dh_spectra(self):
        """Cancel: what has arrived stays, and what was here already comes back.
        They are not asked for again by themselves."""
        self.stop_dh_spectra()
        self._spectra_wanted[self._spectra_date] = time.time()
        for key in expected_sources(self._spectra_date):
            path = _noaa_cache.load_spectra_or_context(self._spectra_date, key)
            if path and key not in self._spectra_paths:
                self._spectra_paths[key] = str(path)
                self.spectrum_lanes[key].set_state(WAITING, "Loading…")
                self._decode_spectrum(key, str(path))
        self._arrange_spectra()

    def on_dh_source_ended(self, source):
        """A source that gave nothing stops waiting now: the last source can be
        minutes away."""
        if self.dh_worker is not None:
            self._say_no_file(source)

    def _no_file_text(self, source):
        return self._absent_text(source, f"No file in the {BY_KEY[source].archive} archive for this date")

    def _absent_text(self, source, final):
        """``final`` for a date with nothing to show, unless EOVSA or OVRO-LWA
        may simply not have got to it: past the latest date it gave when it was
        asked, or recent. Its latest date can come before its spectra do."""
        day = self._spectra_date
        if source not in ("eovsa", "lwa") or day is None:
            return final
        latest = _noaa_cache.load_archive_latest(day).get(source)
        if latest is not None and day > latest:
            return f"Not processed yet: {BY_KEY[source].name}'s latest date was {latest} when asked"
        return NOT_READY if still_growing(day) else final

    def _say_no_file(self, source):
        lane = self.spectrum_lanes[source]
        if lane.state == WAITING and source not in self._spectra_paths:
            lane.set_state(NO_FILE, self._no_file_text(source))
            self._arrange_spectra()

    def on_dh_source_failed(self, source, kind, reason):
        if self.dh_worker is None:
            return
        lane = self.spectrum_lanes[source]
        if lane.state == READY:  # (what was here before stands, as in the cache)
            return
        if kind == "unreachable":
            lane.set_state(UNREACHABLE, f"{lane.source.archive} could not be reached", reason)
            self._arrange_spectra()
        elif kind == "no_room":
            lane.set_state(UNREACHABLE, f"The file could not be kept: {reason}", f"It goes into {told_path(_noaa_cache.cache_dir)}")
            self._arrange_spectra()
        else:
            self._say_no_file(source)

    def on_dh_sources_done(self, done, total):
        if self.dh_worker is not None:
            self.update_job("spectra", f"Spectra: {done} of {total} sources")

    def on_dh_spectra_progress(self, message: str):
        if self.dh_worker is None:
            return
        self.update_job("spectra", message)
        hour = re.search(r"(Yamagawa|HiRAS) hour (\d+ of \d+)", message)
        if hour:
            lane = self.spectrum_lanes[hour.group(1).lower()]
            if lane.state == WAITING:
                lane.activity.start(f"Hour {hour.group(2)}")
                lane.activity.adjustSize()

    def on_dh_partial_ready(self, source: str, path: str):
        """Show a source as soon as it is here."""
        if self.dh_worker is None or not path or not os.path.exists(path):
            return
        self._spectra_paths[source] = path
        self._decode_spectrum(source, path)
        if source == "lwa" and "context" in self._spectra_paths:  # its times have come: the composite needs them too
            self._decode_spectrum("context", self._spectra_paths["context"])

    def on_dh_spectra_ready(self, results: dict, errors: list):
        if self.dh_worker is None:
            return  # cancelled
        for source in expected_sources(self._spectra_date):
            self._say_no_file(source)
        lanes = self.spectrum_lanes
        keep(_noaa_cache.save_no_file_answers, self._spectra_date, [
            key for key in expected_sources(self._spectra_date) if lanes[key].message == self._no_file_text(key)
        ])
        # Its thread is still returning from run(): ``abandon`` keeps it till then
        worker, self.dh_worker = self.dh_worker, None
        abandon(worker)
        self.end_job("spectra")
        self._arrange_spectra()
        if self._spectra_again:
            again, self._spectra_again = self._spectra_again, {}
            self.fetch_dh_spectra(self._spectra_date, sources=list(again))
        else:
            self._tell_unreachable()

    def _tell_unreachable(self):
        self._miss("spectra", [BY_KEY[key].name for key in self.unreachable_spectra()])

    def unreachable_spectra(self):
        """The sources that could not be asked, or whose file is of no use."""
        return [key for key in expected_sources(self._spectra_date) if self.spectrum_lanes[key].state == UNREACHABLE]

    # ----------------------------------------------------------------- actions

    def open_spectrum(self, source):
        """The large view of ``source``, which stays open for the next one."""
        if self.spectrum_lanes[source].image is None:
            return
        if self._spectrum_viewer is None:
            self._spectrum_viewer = SpectrumViewer(self)
        self._spectrum_viewer.show_source(source)
        bring_forward(self._spectrum_viewer)

    def has_data(self, source):
        """Whether the dynamic spectrum viewer can show ``source``: it came as
        data, not as a picture, and there is a main window to open it."""
        return source == "learmonth" and source in self._spectra_paths and self.image.can_be

    def open_as_data(self, source):
        """The levels of ``source`` in the dynamic spectrum viewer, from a file
        that is written into the day's folder of the cache."""
        day = self._spectra_date
        files = [self._spectra_paths[source], _noaa_cache.load_spectra(day, f"{source}_next")]
        self.open_data_file(BY_KEY[source].name, partial(
            learmonth_file, [str(path) for path in files if path], day, str(_noaa_cache.get_date_cache_dir(day)),
        ))

    def open_data_file(self, name, write):
        """What ``write()`` makes a file of, of the station ``name``, in the dynamic
        spectrum viewer."""
        if self._spectrum_file is not None:
            return  # (one is on its way)
        self._spectrum_file = worker = SpectrumFile(write)
        worker.ready.connect(self._on_data_file)
        worker.failed.connect(self._on_no_data_file)
        self.begin_job("data", f"Opening {name} in the dynamic spectrum viewer…", self.leave_data_file)
        worker.start()

    def leave_data_file(self):
        worker, self._spectrum_file = self._spectrum_file, None
        if worker is not None:
            abandon(worker)
            self.end_job("data")

    def _on_data_file(self, path):
        if self._spectrum_file is not None:
            self.leave_data_file()
            self.image.open_spectrum(path)

    def _on_no_data_file(self, detail):
        if self._spectrum_file is not None:
            self.leave_data_file()
            fault(self, "The file of the spectrum could not be written", detail, about="data")

    def spectrum_menu(self, source, position):
        self.menu_of_spectrum(source).exec_(position)

    def menu_of_spectrum(self, source):
        """What there is to do with the spectrum of a ``source``, or for want of it."""
        info = BY_KEY[source]
        lane = self.spectrum_lanes[source]
        menu = QMenu(self)
        if lane.image is None:
            menu.addAction("Try again", lambda: self.try_spectrum_again(source))
            menu.addAction("Open source page", lambda: QDesktopServices.openUrl(QUrl(info.page)))
            return menu
        if self.has_data(source):
            menu.addAction(OPEN_AS_DATA, lambda: self.open_as_data(source))
        menu.addAction("Open large", lambda: self.open_spectrum(source))
        menu.addAction("Save…", lambda: self.save_spectra_image(source))
        menu.addAction("Copy picture", lambda: copy_picture(self, lane.image))
        menu.addAction("Open source page", lambda: QDesktopServices.openUrl(QUrl(info.page)))
        if source in ("eovsa", "context"):
            menu.addAction("Open EOVSA browser (FITS after registering)", lambda: QDesktopServices.openUrl(QUrl(EOVSA_PAGE)))
        if source == "lwa":
            links = _noaa_cache.load_lwa_links(self._spectra_date)
            if links.get("movie"):
                menu.addAction("Open the day's imaging movie", lambda: QDesktopServices.openUrl(QUrl(links["movie"])))
            if links.get("fits"):
                size = size_text(links["fits_bytes"])
                menu.addAction(f"Save the day's FITS ({size})…", lambda: self.save_lwa_fits(links["fits"], links["fits_bytes"]))
        return menu

    def show_callisto_spectrum(self, burst, day=None):
        """A station's own spectrum of a reported ``burst`` (day_events.station_burst)."""
        from .callisto_view import CallistoView

        day = day or self._spectra_date or self.selected_date()
        if day is None:
            return
        if self._callisto_view is None:
            self._callisto_view = CallistoView(self)
        self._callisto_view.show_burst(day, burst)
        bring_forward(self._callisto_view)

    def save_lwa_fits(self, url, size):
        """OVRO-LWA's day as FITS, public and large: its size is said before
        anything starts, and it stays cancellable to the end."""
        if self._fits_saver is not None:
            self.say("A FITS file is being saved already")
            return
        if ask(
            self, "Save the FITS file?", f"The OVRO-LWA dynamic spectrum of the day is {size_text(size)}, which can take a "
            "long time. Stop ends it at any time, and leaves no part of it behind.", "Save…", loses=False,
        ):
            self._save_fits_as(url, size)

    def _save_fits_as(self, url, size):
        target, _ = ask_save_path(self, "Save FITS", os.path.basename(url), "FITS file (*.fits)", ".fits")
        if not target:
            return
        free = shutil.disk_usage(os.path.dirname(target) or ".").free
        if free < size:
            why = f"it is {size_text(size)}, and the disk has {size_text(free)} left"
            fault(self, f"{os.path.basename(target)} could not be saved", why, (ELSEWHERE, lambda: self._save_fits_as(url, size)), about=SAVING)
            return
        self._start_fits(url, target, size)

    def _start_fits(self, url, target, size):
        self._fits_saver = saver = FileSaver(url, target)
        begun = time.monotonic()
        saver.received.connect(self._on_fits_received)
        saver.saved.connect(lambda path: self._on_fits_saved(path, begun))
        saver.error.connect(lambda error: self._on_fits_failed(error, url, target, size, saver.unwritten, begun))
        self.begin_job("fits", f"Saving FITS, {size_text(size)}…", self.cancel_lwa_fits)
        saver.start()

    def _on_fits_received(self, done, total):
        if self._fits_saver is not None:
            self.update_job("fits", f"Saving FITS, {progress_text(done, total)}…")

    def _on_fits_saved(self, path, begun=None):
        self.cancel_lwa_fits()  # (it is still running, having said how it ended)
        toast(self, "FITS file saved", path=path, begun=begun)

    def _on_fits_failed(self, error, url, target, size, unwritten=None, begun=None):
        """The file did not come whole, or could not be written (``unwritten``, why)."""
        self.cancel_lwa_fits()
        logger.warning("The FITS file could not be saved: %s", error)
        if unwritten is not None:
            not_saved(self, target, unwritten, lambda: self._save_fits_as(url, size), begun)
            return
        fault(
            self, f"{os.path.basename(target)} could not be saved", error,
            ("Try again", lambda: self._start_fits(url, target, size)), about=SAVING, begun=begun,
        )

    def cancel_lwa_fits(self):
        saver, self._fits_saver = self._fits_saver, None
        if saver is not None:
            abandon(saver)
        self.end_job("fits")

    def open_radio_downloader(self):
        """e-CALLISTO's FITS come through the app's one radio downloader."""
        from ..radio_data_downloader import launch_gui

        day = self._spectra_date or self.selected_date()
        when = self.day_axis.cursor_datetime()
        if when is None and day is not None:
            when = datetime(day.year, day.month, day.day, 12, 0, 0)
        launch_gui(self, initial_datetime=when, source="ecallisto")

    def _spectrum_name(self, source, suffix):
        date_str = f"{self._spectra_date:%Y%m%d}"
        return f"{BY_KEY[source].save_name}_{date_str}.{suffix}"

    def save_spectra_image(self, source: str, window=None):
        """Save one spectrum: the archive's own bytes if the chosen name asks
        for the file's format, converted otherwise. ``window`` is the one it was
        asked for in, if not this."""
        window = window or self
        # (what is asked for now: while the file gets its name, a fetch or another day can take its place)
        path, image = self._spectra_paths.get(source), self.spectrum_lanes[source].image
        real = image_format(path) if path and os.path.exists(path) else ""
        if not real or real == "srs" and image is None:
            self.say("There is no spectrum here to save")
            return
        kinds = [real] if real == "png" else [real, "png"]
        filters = ";;".join(f"{FILE_KINDS.get(kind, kind.upper() + ' image')} (*.{kind})" for kind in kinds) + ";;All files (*)"
        written = [real, *(bytes(kind).decode() for kind in QImageWriter.supportedImageFormats())]
        target, _ = ask_save_path(
            window, "Save spectrum", self._spectrum_name(source, real), filters, *(f".{kind}" for kind in written)
        )
        if not target:
            return
        suffix = os.path.splitext(target)[1].lstrip(".").lower()
        try:
            if {"jpeg": "jpg"}.get(suffix, suffix) == real:
                with whole_file(target) as unfinished:
                    shutil.copyfile(path, unfinished)
            else:
                save_image(image if real == "srs" else QImage(path), target, suffix.upper())
        except OSError as e:
            not_saved(window, target, e, lambda: self.save_spectra_image(source, window))
            return
        toast(window, "Spectrum saved", path=target)

    def save_all_spectra(self):
        """Every file there is into one folder, as the archives sent them."""
        folder = QFileDialog.getExistingDirectory(self, "Save all spectra into", save_folder())
        if not folder:
            return
        remember_folder(os.path.join(folder, "spectra"))
        paths = dict(self._spectra_paths)  # (others can come during the question below)
        names = {source: os.path.join(folder, self._spectrum_name(source, image_format(path))) for source, path in paths.items()}
        taken = [name for name in names.values() if os.path.exists(name)]
        some = len(taken) > 1
        if taken and not ask(
            self, f"Replace {len(taken)} files?" if some else f"Replace {os.path.basename(taken[0])}?",
            f"{'They are' if some else 'It is'} in {told_path(folder)} already. What is there now would be lost.",
            "Replace them" if some else "Replace it", "Keep them" if some else "Keep it",
        ):
            return
        try:
            for source, name in names.items():
                with whole_file(name) as unfinished:
                    shutil.copyfile(paths[source], unfinished)
        except OSError as e:
            not_saved(self, name, e, self.save_all_spectra)
            return
        toast(self, f"{counted(len(names), 'file')} saved", path=folder)

    def save_spectra_stack(self):
        day = self._spectra_date
        axis = self.day_axis
        name = f"Radio_spectra_{day:%Y%m%d}_{hhmm(axis.start).replace(':', '')}-{hhmm(axis.end).replace(':', '')}.png"
        picture = self.render_spectra_stack(figure_palette(dark=False))  # (as it is now, not once the file has a name)
        target, _ = ask_save_path(self, "Save picture", name, "PNG image (*.png)", ".png")
        if not target:
            return
        try:
            save_image(picture, target, "PNG")
        except OSError as e:
            not_saved(self, target, e, self.save_spectra_stack)
            return
        toast(self, "Picture saved", path=target)

    def stack_caveats(self, lanes):
        """What a reader of the figure has to know about the data in ``lanes``.
        The window's notes on what could not be proved are for the window: a
        figure shows what it shows, and says nothing of what it left out."""
        notes = [part for lane in lanes for part in getattr(getattr(lane, "registration", None), "note", "").split(" · ")]
        day = self._spectra_date
        if day and still_growing(day) and any(
            lane.registration.gaps() for lane in lanes if lane in [self.spectrum_lanes[key] for key in NICT_LANES]
        ):
            notes.append(NOT_YET_FIGURE)
        return " · ".join(dict.fromkeys(note for note in notes if note and note != SMALL_HOURS_UNPROVEN))

    def render_spectra_stack(self, palette):
        """The stack as now, at twice its size, with what a page needs around
        it: date, time axis, band labels, what to know of the data, credits."""
        axis = self.day_axis
        rows = [row for row in self._rows() if row.isVisibleTo(self.spectra_stack)]
        kept = [row for row in rows if row.has_time() and (row is not self.callisto_lane or row.bursts)]
        left, right = rows[0].column()
        width = int(self.spectra_stack.width())
        head, foot, margin = 44, 20, STACK_MARGIN
        caveats = self.stack_caveats(kept)
        meta = QFontMetrics(text_font(FONT_CAPTION))
        said = meta.boundingRect(0, 0, width, 0, Qt.TextWordWrap, caveats).height() if caveats else 0
        foot += said + SPACE_XS if caveats else 0
        # (in a low window a lane has one line, and does without its band)
        heights = [
            max(row.height(), LEAST_LANE) if isinstance(row, SpectrumLane) and row.full() else row.height() for row in kept
        ]
        height = head + sum(heights) + foot
        image = QImage((width + 2 * margin) * 2, (height + 2 * margin) * 2, QImage.Format_RGB32)
        image.fill(QColor(palette["window"]))
        painter = QPainter(image)
        painter.setRenderHints(QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        painter.scale(2, 2)
        painter.translate(margin, margin)
        painter.setPen(QColor(palette["text"]))
        painter.setFont(text_font(FONT_CAPTION, "medium"))
        day = self._spectra_date
        title = f"{day:%Y-%m-%d} · {hhmm(axis.start)}–{hhmm(axis.end)} UTC · high frequency at the top of each lane"
        painter.drawText(QRectF(0, 0, width, 20), Qt.AlignVCenter | Qt.AlignLeft, title)
        self._paint_ruler(painter, left, right, 20, palette)
        y = head
        for row, tall in zip(kept, heights):
            painter.save()
            painter.translate(0, y)
            row.paint_row(painter, width, tall, left, right, axis.start, axis.end, palette)
            if axis.cursor is not None:
                x = left + (axis.cursor - axis.start) / (axis.end - axis.start) * (right - left)
                paint_cursor(painter, x, tall, left, right, palette)
            painter.restore()
            y += tall
        painter.setPen(QColor(palette["text_3"]))
        painter.setFont(text_font(FONT_CAPTION))
        if caveats:
            painter.drawText(QRectF(0, height - foot + SPACE_XS, width, said), Qt.TextWordWrap, caveats)
        painter.drawText(
            QRectF(0, height - foot, width, foot), Qt.AlignBottom | Qt.AlignLeft,
            "Data: CDAW NASA, NoRP, Nançay, NICT, EOVSA, OVRO-LWA, BoM Learmonth, e-CALLISTO",
        )
        painter.end()
        return image

    def _paint_ruler(self, painter, left, right, top, palette):
        axis = self.day_axis
        span = axis.end - axis.start
        per_hour = (right - left) / span
        step = next((s for s in (1 / 6, 0.25, 0.5, 1, 2, 3, 4, 6) if s * per_hour >= 64), 6)
        painter.setFont(text_font(FONT_CAPTION))
        painter.setPen(QColor(palette["text_3"]))
        tick = np.ceil(axis.start / step) * step
        while tick <= axis.end + 1e-6:
            x = left + (tick - axis.start) * per_hour
            painter.drawText(QRectF(x - 30, top, 60, 16), Qt.AlignCenter, hhmm(tick))
            painter.drawLine(int(x), top + 16, int(x), top + 22)
            tick += step
