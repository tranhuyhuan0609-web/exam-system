"""The formulas of each chapter of the six seeded SGK "Kết nối tri thức" books (Toán, Vật lí 10-12).

Data only, used by `generate_k12_study_lessons` for the FORMULA_BOX of a chapter lesson (the offline template used to
pick the first `$...=...$` of the questions, which gave `x_0=2`). Every entry is LaTeX without delimiters, in the SGK's
notation, and is checked by KaTeX through the B02 validator when a lesson is built. They are H2Edu's own wording of
textbook-standard results: definitions and formulas, never a question or an answer.

Keys are the taxonomy `code_path` of the chapter.
"""

from __future__ import annotations

CHAPTER_FORMULAS: dict[str, tuple[str, ...]] = {
    # --- Toán 10 ---------------------------------------------------------------------------------------------------
    "k12.math.toan_10.c1": (
        r"A\cap B=\{x\mid x\in A\ \text{và}\ x\in B\}",
        r"A\cup B=\{x\mid x\in A\ \text{hoặc}\ x\in B\}",
        r"A\setminus B=\{x\mid x\in A,\ x\notin B\}",
        r"n(A\cup B)=n(A)+n(B)-n(A\cap B)",
        r"\text{Tập hợp có } n \text{ phần tử có } 2^n \text{ tập con}",
    ),
    "k12.math.toan_10.c2": (
        r"ax+by\le c\ \text{xác định một nửa mặt phẳng bờ } ax+by=c",
        r"\text{Miền nghiệm của hệ là phần chung của các nửa mặt phẳng}",
        r"F=ax+by\ \text{đạt giá trị lớn nhất, nhỏ nhất tại một đỉnh của miền nghiệm}",
    ),
    "k12.math.toan_10.c3": (
        r"a^2=b^2+c^2-2bc\cos A",
        r"\dfrac{a}{\sin A}=\dfrac{b}{\sin B}=\dfrac{c}{\sin C}=2R",
        r"S=\dfrac12 bc\sin A",
        r"S=\sqrt{p(p-a)(p-b)(p-c)},\ p=\dfrac{a+b+c}{2}",
        r"S=pr",
    ),
    "k12.math.toan_10.c4": (
        r"\overrightarrow{AB}+\overrightarrow{BC}=\overrightarrow{AC}",
        r"\vec a\cdot\vec b=|\vec a|\,|\vec b|\cos(\vec a,\vec b)",
        r"\vec a\cdot\vec b=x_1x_2+y_1y_2",
        r"|\vec a|=\sqrt{x^2+y^2}",
    ),
    "k12.math.toan_10.c5": (
        r"\bar x=\dfrac{x_1+x_2+\dots+x_n}{n}",
        r"\Delta=x_{\max}-x_{\min}",
        r"\Delta_Q=Q_3-Q_1",
        r"s^2=\dfrac1n\sum_{i=1}^{n}(x_i-\bar x)^2",
        r"s=\sqrt{s^2}",
    ),
    "k12.math.toan_10.c6": (
        r"y=ax^2+bx+c\ (a\ne0)",
        r"\Delta=b^2-4ac",
        r"x_I=-\dfrac{b}{2a}",
        r"I\left(-\dfrac{b}{2a};-\dfrac{\Delta}{4a}\right)",
    ),
    "k12.math.toan_10.c7": (
        r"d(M,\Delta)=\dfrac{|ax_0+by_0+c|}{\sqrt{a^2+b^2}}",
        r"(x-a)^2+(y-b)^2=R^2",
        r"x^2+y^2-2ax-2by+c=0,\ R=\sqrt{a^2+b^2-c}",
        r"ax+by+c=0\ \text{có vectơ pháp tuyến } \vec n=(a;b)",
    ),
    "k12.math.toan_10.c8": (
        r"P_n=n!",
        r"A_n^k=\dfrac{n!}{(n-k)!}",
        r"C_n^k=\dfrac{n!}{k!\,(n-k)!}",
        r"P(A)=\dfrac{n(A)}{n(\Omega)}",
    ),
    # --- Toán 11 ---------------------------------------------------------------------------------------------------
    "k12.math.toan_11.c1": (
        r"\sin^2\alpha+\cos^2\alpha=1",
        r"\sin 2\alpha=2\sin\alpha\cos\alpha",
        r"\cos 2\alpha=\cos^2\alpha-\sin^2\alpha",
        r"\sin(a+b)=\sin a\cos b+\cos a\sin b",
        r"T=\dfrac{2\pi}{|k|}\ (\sin kx,\ \cos kx),\quad T=\dfrac{\pi}{|k|}\ (\tan kx,\ \cot kx)",
    ),
    "k12.math.toan_11.c2": (
        r"u_n=u_1+(n-1)d",
        r"S_n=\dfrac{n\,[2u_1+(n-1)d]}{2}",
        r"u_n=u_1q^{n-1}",
        r"S_n=\dfrac{u_1(1-q^n)}{1-q}\ (q\ne1)",
    ),
    "k12.math.toan_11.c3": (
        r"m_i=\dfrac{a_i+a_{i+1}}{2}",
        r"\bar x=\dfrac{n_1m_1+n_2m_2+\dots+n_km_k}{n}",
        r"M_e=u_m+\dfrac{\dfrac n2-C}{n_m}\,h",
    ),
    "k12.math.toan_11.c4": (
        r"V-E+F=2\ \text{(hệ thức Euler)}",
        r"\text{Lăng trụ } n\text{-giác: } 2n \text{ đỉnh, } 3n \text{ cạnh, } n+2 \text{ mặt}",
        r"\text{Hình chóp } n\text{-giác: } n+1 \text{ đỉnh, } 2n \text{ cạnh, } n+1 \text{ mặt}",
        r"MN \text{ là đường trung bình: } MN\parallel BC,\ MN=\dfrac12BC",
    ),
    "k12.math.toan_11.c5": (
        r"\lim\dfrac{an^2+bn+c}{dn^2+en+f}=\dfrac ad\ (d\ne0)",
        r"\lim_{x\to x_0}\dfrac{x^n-x_0^n}{x-x_0}=nx_0^{\,n-1}",
        r"f \text{ liên tục tại } x_0 \Leftrightarrow \lim_{x\to x_0}f(x)=f(x_0)",
    ),
    "k12.math.toan_11.c6": (
        r"\log_a b=c \Leftrightarrow a^c=b",
        r"\log_a(bc)=\log_a b+\log_a c",
        r"\log_a b^k=k\log_a b",
        r"a^m\cdot a^n=a^{m+n}",
        r"a>1:\ a^x \text{ đồng biến};\quad 0<a<1:\ a^x \text{ nghịch biến}",
    ),
    "k12.math.toan_11.c7": (
        r"(x^n)'=nx^{n-1}",
        r"(u\pm v)'=u'\pm v'",
        r"\left(\dfrac uv\right)'=\dfrac{u'v-uv'}{v^2}",
        r"y-y_0=f'(x_0)(x-x_0)",
    ),
    "k12.math.toan_11.c8": (
        r"d\perp(P) \Leftrightarrow d \text{ vuông góc với hai đường thẳng cắt nhau nằm trong } (P)",
        r"V_{\text{chóp}}=\dfrac13S_{\text{đáy}}\cdot h",
        r"V_{\text{lăng trụ}}=S_{\text{đáy}}\cdot h",
        r"\text{Đường chéo hình lập phương cạnh } a \text{ bằng } a\sqrt3",
    ),
    "k12.math.toan_11.c9": (
        r"P(\overline A)=1-P(A)",
        r"P(A\cup B)=P(A)+P(B)-P(AB)",
        r"A, B \text{ độc lập} \Leftrightarrow P(AB)=P(A)P(B)",
    ),
    # --- Toán 12 ---------------------------------------------------------------------------------------------------
    "k12.math.toan_12.c1": (
        r"f'(x)>0 \text{ trên } K \Rightarrow f \text{ đồng biến trên } K",
        r"x_0 \text{ là điểm cực trị} \Leftrightarrow f'(x_0)=0 \text{ và } f'(x) \text{ đổi dấu tại } x_0",
        r"y=\dfrac{ax+b}{cx+d}:\ \text{tiệm cận đứng } x=-\dfrac dc,\ \text{tiệm cận ngang } y=\dfrac ac",
    ),
    "k12.math.toan_12.c2": (
        r"\overrightarrow{AB}=(x_B-x_A;\,y_B-y_A;\,z_B-z_A)",
        r"AB=\sqrt{(x_B-x_A)^2+(y_B-y_A)^2+(z_B-z_A)^2}",
        r"\vec a\cdot\vec b=x_1x_2+y_1y_2+z_1z_2",
        r"I\left(\dfrac{x_A+x_B}{2};\dfrac{y_A+y_B}{2};\dfrac{z_A+z_B}{2}\right)",
    ),
    "k12.math.toan_12.c3": (
        r"s^2=\dfrac1n\sum_{i=1}^{k}n_i(m_i-\bar x)^2",
        r"s=\sqrt{s^2}",
        r"\Delta_Q=Q_3-Q_1",
        r"Q_k=u_m+\dfrac{\dfrac{kn}{4}-C}{n_m}\,h",
    ),
    "k12.math.toan_12.c4": (
        r"\int x^n\,dx=\dfrac{x^{n+1}}{n+1}+C\ (n\ne-1)",
        r"\int\dfrac{dx}{x}=\ln|x|+C",
        r"\int_a^b f(x)\,dx=F(b)-F(a)",
        r"S=\int_a^b|f(x)-g(x)|\,dx",
    ),
    "k12.math.toan_12.c5": (
        r"d(M,(P))=\dfrac{|ax_0+by_0+cz_0+d|}{\sqrt{a^2+b^2+c^2}}",
        r"a(x-x_0)+b(y-y_0)+c(z-z_0)=0",
        r"(x-a)^2+(y-b)^2+(z-c)^2=R^2",
        r"x^2+y^2+z^2-2ax-2by-2cz+d=0,\ R=\sqrt{a^2+b^2+c^2-d}",
    ),
    "k12.math.toan_12.c6": (
        r"P(A\mid B)=\dfrac{P(AB)}{P(B)}",
        r"P(B)=P(A)P(B\mid A)+P(\overline A)P(B\mid\overline A)",
        r"P(A\mid B)=\dfrac{P(A)P(B\mid A)}{P(B)}",
    ),
    # --- Vật lí 10 -------------------------------------------------------------------------------------------------
    "k12.physics.vat_li_10.c1": (
        r"\bar A=\dfrac{A_1+A_2+\dots+A_n}{n}",
        r"\Delta A_i=|\bar A-A_i|",
        r"\delta A=\dfrac{\Delta A}{\bar A}\cdot100\%",
    ),
    "k12.physics.vat_li_10.c2": (
        r"v=v_0+at",
        r"s=v_0t+\dfrac12at^2",
        r"v^2-v_0^2=2as",
        r"h=\dfrac12gt^2,\quad v=gt",
    ),
    "k12.physics.vat_li_10.c3": (
        r"\vec a=\dfrac{\vec F}{m}",
        r"\vec F_{12}=-\vec F_{21}",
        r"P=mg",
        r"F_{ms}=\mu N",
    ),
    "k12.physics.vat_li_10.c4": (
        r"A=Fs\cos\alpha",
        r"\mathcal P=\dfrac At",
        r"W_d=\dfrac12mv^2,\quad W_t=mgh",
        r"W=W_d+W_t=\text{hằng số (chỉ có trọng lực sinh công)}",
    ),
    "k12.physics.vat_li_10.c5": (
        r"\vec p=m\vec v",
        r"\vec F\,\Delta t=\Delta\vec p",
        r"m_1\vec v_1+m_2\vec v_2=m_1\vec v_1'+m_2\vec v_2'",
        r"v'=\dfrac{m_1v_1+m_2v_2}{m_1+m_2}\ \text{(va chạm mềm)}",
    ),
    "k12.physics.vat_li_10.c6": (
        r"\omega=\dfrac{2\pi}{T}=2\pi f",
        r"v=\omega r",
        r"a_{ht}=\dfrac{v^2}{r}=\omega^2r",
        r"F_{ht}=ma_{ht}",
    ),
    "k12.physics.vat_li_10.c7": (
        r"F_{dh}=k|\Delta\ell|",
        r"p=\dfrac FS",
        r"p=\rho gh",
        r"F_A=\rho gV",
    ),
    # --- Vật lí 11 -------------------------------------------------------------------------------------------------
    "k12.physics.vat_li_11.c1": (
        r"x=A\cos(\omega t+\varphi)",
        r"T=\dfrac{2\pi}{\omega},\quad f=\dfrac1T",
        r"v_{\max}=\omega A,\quad a_{\max}=\omega^2A",
        r"T=2\pi\sqrt{\dfrac mk}",
    ),
    "k12.physics.vat_li_11.c2": (
        r"\lambda=vT=\dfrac vf",
        r"\Delta\varphi=\dfrac{2\pi d}{\lambda}",
        r"c=3\cdot10^{8}\ \text{m/s},\quad \lambda=\dfrac cf",
    ),
    "k12.physics.vat_li_11.c3": (
        r"F=k\dfrac{|q_1q_2|}{r^2}",
        r"E=k\dfrac{|q|}{r^2}",
        r"F=qE",
        r"U=Ed",
    ),
    "k12.physics.vat_li_11.c4": (
        r"I=\dfrac{\Delta q}{\Delta t}",
        r"I=\dfrac UR",
        r"I=\dfrac{\xi}{R+r}",
        r"\mathcal P=I^2R",
        r"R_{nt}=R_1+R_2,\quad \dfrac1{R_{ss}}=\dfrac1{R_1}+\dfrac1{R_2}",
    ),
    # --- Vật lí 12 -------------------------------------------------------------------------------------------------
    "k12.physics.vat_li_12.c1": (
        r"T(\text{K})=t(^\circ\text{C})+273",
        r"Q=mc\,\Delta t",
        r"Q=\lambda m,\quad Q=Lm",
        r"\Delta U=A+Q",
    ),
    "k12.physics.vat_li_12.c2": (
        r"pV=\text{hằng số}\ (T\text{ không đổi})",
        r"\dfrac VT=\text{hằng số}\ (p\text{ không đổi})",
        r"\dfrac pT=\text{hằng số}\ (V\text{ không đổi})",
        r"\dfrac{pV}{T}=\text{hằng số},\quad pV=nRT",
    ),
    "k12.physics.vat_li_12.c3": (
        r"F=BIl\sin\alpha",
        r"B=2\cdot10^{-7}\dfrac Ir",
        r"\Phi=BS\cos\alpha",
        r"|e_c|=\dfrac{|\Delta\Phi|}{\Delta t}",
    ),
    "k12.physics.vat_li_12.c4": (
        r"N=A-Z",
        r"W_{lk}=\Delta m\,c^2,\quad 1\,\text{u}=931{,}5\ \text{MeV}/c^2",
        r"N=N_0\,2^{-t/T}",
    ),
}
