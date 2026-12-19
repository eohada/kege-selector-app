# Тригонометрия с нуля: окружность, функции и формулы

Тригонометрия — один из самых благодарных разделов профильного ЕГЭ по математике. Она встречается сразу в нескольких номерах: в вычислениях (**задание №7**), в простейших уравнениях (**задание №6**), в уравнениях с отбором корней (**задание №13**), в геометрии и векторах (**№1, №2, №3, №14, №17**), а иногда и в производной (**№8, №12**) или параметрах (**№18**). Хорошая новость состоит в том, что **учить наизусть десятки формул не нужно**: почти вся тригонометрия вырастает из одной картинки — единичной окружности.

В этой главе мы разберём тему с абсолютного нуля: от перевода градусов в радианы и устройства окружности до формул приведения, двойного угла, понижения степени и обратных функций. После прохождения модуля вы будете видеть углы и знаки глазами, а не гадать по таблице.

[IMPORTANT title="Что вы освоите"]
1. Уверенно переводить углы между градусами и радианами, работать с отрицательными и большими углами (обороты $2\pi k$).
2. Считывать $\cos\alpha$, $\sin\alpha$, $\operatorname{tg}\alpha$ и $\operatorname{ctg}\alpha$ прямо с тригонометрической окружности и мгновенно определять знаки по четвертям.
3. Восстанавливать табличные значения во всех четырёх четвертях без зубрёжки — только по симметрии.
4. Применять основное тригонометрическое тождество, его следствия, свойства чётности и периодичности.
5. Безошибочно раскрывать любые формулы приведения, формулы суммы, двойного угла и понижения степени.
6. Правильно пользоваться функциями $\arcsin$, $\arccos$, $\operatorname{arctg}$, $\operatorname{arcctg}$ и понимать их области значений.
[/IMPORTANT]

**Предварительные знания:** вам понадобятся обыкновенные дроби (приведение к общему знаменателю), модуль, квадратный корень и понятие прямоугольного треугольника из школьной геометрии.

---

## 1. Углы: градусы, радианы и обороты $2\pi k$

В обычной жизни углы измеряют в градусах: прямой угол — $90^\circ$, развёрнутый — $180^\circ$, полный оборот — $360^\circ$. Но в математическом анализе, тригонометрических уравнениях и задачах ЕГЭ гораздо удобнее **радианная мера угла**.

[DEFINITION title="Радиан"]
Один **радиан** ($1\text{ рад}$) — это величина центрального угла окружности радиуса $R$, который опирается на дугу длины $R$. Так как длина всей окружности равна $2\pi R$, полный оборот равен $2\pi$ радиан, а развёрнутый угол — $\pi$ радиан.
[/DEFINITION]

Если радиус окружности равен $1$ (такую окружность называют **единичной**), то радианная мера угла численно совпадает с длиной дуги, которую этот угол отсекает. Поэтому в математике слово «радиан» обычно опускают и пишут просто $\frac{\pi}{3}$ вместо «$\frac{\pi}{3}$ радиан».

[FORMULA title="Перевод между градусами и радианами"]
$$\pi\text{ рад} = 180^\circ$$
$$\alpha_{\text{рад}} = \alpha^\circ \cdot \frac{\pi}{180^\circ}, \qquad \alpha^\circ = \alpha_{\text{рад}} \cdot \frac{180^\circ}{\pi}.$$
[/FORMULA]

Основные соответствия, которые встречаются в ЕГЭ почти в каждой задаче:

| Градусы | $0^\circ$ | $30^\circ$ | $45^\circ$ | $60^\circ$ | $90^\circ$ | $120^\circ$ | $135^\circ$ | $150^\circ$ | $180^\circ$ | $270^\circ$ | $360^\circ$ |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Радианы | $0$ | $\frac{\pi}{6}$ | $\frac{\pi}{4}$ | $\frac{\pi}{3}$ | $\frac{\pi}{2}$ | $\frac{2\pi}{3}$ | $\frac{3\pi}{4}$ | $\frac{5\pi}{6}$ | $\pi$ | $\frac{3\pi}{2}$ | $2\pi$ |

[TIP title="Быстрый способ переводить дроби с π в уме"]
Просто мысленно подставьте вместо $\pi$ число $180^\circ$. Например: $\frac{5\pi}{6} = \frac{5 \cdot 180^\circ}{6} = 5 \cdot 30^\circ = 150^\circ$. А обратно удобно раскладывать через опорные углы: $210^\circ = 180^\circ + 30^\circ = \pi + \frac{\pi}{6} = \frac{7\pi}{6}$.
[/TIP]

### Направление поворота и произвольные углы

В геометрии угол между лучами всегда лежит от $0^\circ$ до $180^\circ$. В тригонометрии угол понимают шире — как **поворот радиуса** из стартовой точки $A(1;0)$ на правой части оси $Ox$:

- **Положительный угол** ($\alpha > 0$) — поворот **против часовой стрелки**.
- **Отрицательный угол** ($\alpha < 0$) — поворот **по часовой стрелке**.
- **Полный оборот** равен $2\pi$ ($360^\circ$). Если добавить к углу любое целое число полных оборотов $2\pi k$ ($k \in \mathbb{Z}$), точка на окружности вернётся точно на то же место!

[EXAMPLE title="Перевод углов и выделение полных оборотов"]
Переведите в радианы $225^\circ$ и $-150^\circ$. Затем определите, в какой четверти лежит угол $\frac{17\pi}{6}$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. $225^\circ = 180^\circ + 45^\circ = \pi + \frac{\pi}{4} = \frac{5\pi}{4}$.
2. $-150^\circ = -150^\circ \cdot \frac{\pi}{180^\circ} = -\frac{5\pi}{6}$.
3. В угле $\frac{17\pi}{6}$ выделим целое число полных оборотов $2\pi = \frac{12\pi}{6}$:
$$\frac{17\pi}{6} = \frac{12\pi}{6} + \frac{5\pi}{6} = 2\pi + \frac{5\pi}{6}.$$
После одного полного оборота мы попадаем в ту же точку, что и $\frac{5\pi}{6} = 150^\circ$. Это **II четверть**.
[/SOLUTION]

[EXAMPLE title="Отрицательный большой угол"]
Найдите угол из промежутка $[0; 2\pi)$, который попадает в ту же точку окружности, что и $-\frac{13\pi}{4}$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Прибавляем полные обороты $2\pi = \frac{8\pi}{4}$, пока угол не попадёт в $[0; 2\pi)$:
$$-\frac{13\pi}{4} + 2 \cdot 2\pi = -\frac{13\pi}{4} + \frac{16\pi}{4} = \frac{3\pi}{4}.$$
Проверим: $0 \le \frac{3\pi}{4} < 2\pi$, значит угол найден верно (II четверть, $135^\circ$).
[/SOLUTION]

[CHECKPOINT key="trig-rad-01" question="Чему равен угол $\frac{7\pi}{6}$ в градусах?" options="$150^\circ$|$210^\circ$|$240^\circ$|$330^\circ$" answer="$210^\circ$" explanation="Подставляем $\pi = 180^\circ$: $\frac{7 \cdot 180^\circ}{6} = 7 \cdot 30^\circ = 210^\circ$." hint="Поделите $180^\circ$ на $6$ и умножьте на $7$."]

[INTERACTIVE type="math" key="trig-rad-deg" prompt="Переведите угол $\frac{5\pi}{4}$ в градусы (введите только число)." answer="225" validator="numeric" hint="$\frac{\pi}{4} = 45^\circ$, умножьте на $5$." explanation="$\frac{5\pi}{4} = 5 \cdot 45^\circ = 225^\circ$."]

---

## 2. Тригонометрическая окружность: почему $\cos\alpha = x$, а $\sin\alpha = y$

В прямоугольном треугольнике с острым углом $\alpha$ и гипотенузой $c$:
$$\cos\alpha = \frac{\text{прилежащий катет}}{\text{гипотенуза}}, \qquad \sin\alpha = \frac{\text{противолежащий катет}}{\text{гипотенуза}}.$$

Теперь поместим этот треугольник в координатную плоскость так, чтобы вершина острого угла $\alpha$ стояла в начале координат $O(0;0)$, прилежащий катет лежал на оси $Ox$, а гипотенуза имела длину $R = 1$.

[GEOMETRY]
{"title":"Прямоугольный треугольник в единичной окружности","items":[{"type":"point","name":"O","x":240,"y":270,"label":"O(0;0)"},{"type":"point","name":"P","x":410,"y":155,"label":"P(cos α; sin α)"},{"type":"point","name":"H","x":410,"y":270,"label":"H(x;0)"},{"type":"point","name":"R","x":444,"y":270,"label":"1"},{"type":"circle","center":"O","radius":204,"color":"#94A3B8"},{"type":"polygon","points":["O","H","P"],"fill":"#EEF2FF","color":"#4F46E5"},{"type":"segment","from":"O","to":"H","color":"#4F46E5"},{"type":"segment","from":"H","to":"P","color":"#059669"},{"type":"segment","from":"O","to":"P","color":"#0F172A"},{"type":"angle","a":"H","vertex":"O","b":"P","radius":44,"color":"#D97706"},{"type":"angle","a":"O","vertex":"H","b":"P","radius":24,"color":"#475569","right":true},{"type":"label","x":308,"y":294,"text":"x = cos α"},{"type":"label","x":420,"y":216,"text":"y = sin α"},{"type":"label","x":300,"y":198,"text":"R = 1"},{"type":"label","x":292,"y":256,"text":"α"}]}
[/GEOMETRY]

Так как гипотенуза $OP = 1$, деление на $1$ ничего не меняет:
- длина горизонтального катета $OH$ равна $x = \cos\alpha$;
- длина вертикального катета $HP$ равна $y = \sin\alpha$.

Вот и весь секрет! Когда точка $P$ движется дальше в II, III и IV четверти, определение через координаты $(x; y)$ продолжает работать без всяких исключений:

[DEFINITION title="Косинус, синус, тангенс и котангенс на окружности"]
Пусть точка $P_\alpha$ получена поворотом точки $(1;0)$ вокруг начала координат на угол $\alpha$. Тогда:
$$\cos\alpha = x_{P_\alpha}, \qquad \sin\alpha = y_{P_\alpha},$$
$$\operatorname{tg}\alpha = \frac{\sin\alpha}{\cos\alpha} \quad (\cos\alpha \ne 0), \qquad \operatorname{ctg}\alpha = \frac{\cos\alpha}{\sin\alpha} \quad (\sin\alpha \ne 0).$$
[/DEFINITION]

Из этого определения мгновенно следуют границы значений: так как точка лежит на окружности радиуса $1$, её координаты не могут выйти за отрезок $[-1; 1]$:
$$-1 \le \cos\alpha \le 1, \qquad -1 \le \sin\alpha \le 1.$$
А вот тангенс и котангенс могут принимать **любые действительные значения** от $-\infty$ до $+\infty$ (кроме точек, где знаменатель обращается в нуль).

### Ось тангенсов и ось котангенсов

У тангенса и котангенса тоже есть удобный геометрический смысл:
- **Ось тангенсов** — это вертикальная касательная $x = 1$ к единичной окружности в точке $(1;0)$. Если продлить луч $OP_\alpha$ до пересечения с прямой $x = 1$, то ордината (высота) точки пересечения будет равна $\operatorname{tg}\alpha$. Когда $\alpha = \pm\frac{\pi}{2} + \pi k$, луч вертикален и параллелен прямой $x = 1$, поэтому $\operatorname{tg}\alpha$ не существует.
- **Ось котангенсов** — это горизонтальная касательная $y = 1$ в точке $(0;1)$. Абсцисса пересечения луча $OP_\alpha$ с прямой $y = 1$ равна $\operatorname{ctg}\alpha$. Когда $\alpha = \pi k$, луч горизонтален, поэтому $\operatorname{ctg}\alpha$ не существует.

### Полная тригонометрическая окружность

Изучите эту иллюстрацию — она заменяет десятки страниц таблиц. Обратите внимание на три «этажа» координат в первой четверти: $\frac{1}{2} < \frac{\sqrt{2}}{2} < \frac{\sqrt{3}}{2}$ (приближённо $0{,}5 < 0{,}71 < 0{,}87$).

![Полная тригонометрическая окружность с углами и координатами](asset:unit-circle-full)
Подпись: на окружности радиуса 1 каждая точка $P_\alpha$ имеет координаты $(\cos\alpha; \sin\alpha)$.

### Знаки функций по четвертям

Чтобы определить знак, не нужно ничего зубрить — просто посмотрите, где положительна соответствующая координата:
- $\sin\alpha = y$ положителен **сверху** (I и II четверти) и отрицателен снизу (III и IV).
- $\cos\alpha = x$ положителен **справа** (I и IV четверти) и отрицателен слева (II и III).
- $\operatorname{tg}\alpha = \frac{y}{x}$ и $\operatorname{ctg}\alpha = \frac{x}{y}$ положительны там, где **одинаковые знаки** $x$ и $y$ (I и III четверти), и отрицательны в II и IV.

![Знаки синуса, косинуса, тангенса и котангенса по четвертям](asset:trig-signs-quadrants)
Подпись: знаки $\sin\alpha$ определяются полуплоскостью по $y$, $\cos\alpha$ — по $x$, $\operatorname{tg}\alpha$ и $\operatorname{ctg}\alpha$ — совпадением знаков $x$ и $y$.

[EXAMPLE title="Определяем знаки произведения"]
Определите знак выражения $A = \sin 140^\circ \cdot \cos 215^\circ \cdot \operatorname{tg} 300^\circ$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. $140^\circ$ — II четверть ($90^\circ < 140^\circ < 180^\circ$): $\sin 140^\circ > 0$ ($+$).
2. $215^\circ$ — III четверть ($180^\circ < 215^\circ < 270^\circ$): $\cos 215^\circ < 0$ ($-$).
3. $300^\circ$ — IV четверть ($270^\circ < 300^\circ < 360^\circ$): $\operatorname{tg} 300^\circ < 0$ ($-$).
Итоговый знак: $(+) \cdot (-) \cdot (-) = (+)$, то есть $A > 0$.
[/SOLUTION]

[CHECKPOINT key="trig-sign-01" question="В какой четверти одновременно $\cos\alpha < 0$ и $\sin\alpha > 0$?" options="I четверть|II четверть|III четверть|IV четверть" answer="II четверть" explanation="Во II четверти абсцисса $x = \cos\alpha$ отрицательна, а ордината $y = \sin\alpha$ положительна." hint="На координатной плоскости $x < 0$ — это левая часть, а $y > 0$ — верхняя."]

[CHECKPOINT key="trig-sign-02" question="При каком значении $a$ уравнение $\sin x = a$ НЕ имеет решений?" options="$a = -1$|$a = 0{,}99$|$a = \frac{\sqrt{5}}{2}$|$a = -\frac{\sqrt{3}}{2}$" answer="$a = \frac{\sqrt{5}}{2}$" explanation="Так как $\sqrt{5} > 2$, получаем $\frac{\sqrt{5}}{2} > 1$, что выходит за границы $[-1; 1]$." hint="Сравните числитель и знаменатель: какое число больше $1$?"]

---

## 3. Табличные значения и симметрия без зубрёжки

Достаточно запомнить только первую четверть — и даже её легко восстановить по «правилу ладони» или корням $\frac{\sqrt{0}}{2}, \frac{\sqrt{1}}{2}, \frac{\sqrt{2}}{2}, \frac{\sqrt{3}}{2}, \frac{\sqrt{4}}{2}$:

| Функция | $0$ ($0^\circ$) | $\frac{\pi}{6}$ ($30^\circ$) | $\frac{\pi}{4}$ ($45^\circ$) | $\frac{\pi}{3}$ ($60^\circ$) | $\frac{\pi}{2}$ ($90^\circ$) |
|---|---|---|---|---|---|
| $\sin\alpha$ | $\frac{\sqrt{0}}{2} = 0$ | $\frac{\sqrt{1}}{2} = \frac{1}{2}$ | $\frac{\sqrt{2}}{2}$ | $\frac{\sqrt{3}}{2}$ | $\frac{\sqrt{4}}{2} = 1$ |
| $\cos\alpha$ | $1$ | $\frac{\sqrt{3}}{2}$ | $\frac{\sqrt{2}}{2}$ | $\frac{1}{2}$ | $0$ |
| $\operatorname{tg}\alpha$ | $0$ | $\frac{\sqrt{3}}{3}$ | $1$ | $\sqrt{3}$ | не опр. |
| $\operatorname{ctg}\alpha$ | не опр. | $\sqrt{3}$ | $1$ | $\frac{\sqrt{3}}{3}$ | $0$ |

[TIP title="Как запомнить дроби со знаменателем 6, 4 и 3 во всех четвертях"]
У всех точек со знаменателем **$6$** ($\frac{\pi}{6}, \frac{5\pi}{6}, \frac{7\pi}{6}, \frac{11\pi}{6}$) угол до оси $Ox$ равен $30^\circ$, значит по модулю всегда $\vert\cos\vert = \frac{\sqrt{3}}{2}$ (точка близко к горизонтали!), а $\vert\sin\vert = \frac{1}{2}$ (точка низко!). У точек со знаменателем **$3$** ($\frac{\pi}{3}, \frac{2\pi}{3}, \frac{4\pi}{3}, \frac{5\pi}{3}$) — наоборот: высоко, значит $\vert\sin\vert = \frac{\sqrt{3}}{2}$, а $\vert\cos\vert = \frac{1}{2}$. У точек со знаменателем **$4$** оба модуля равны $\frac{\sqrt{2}}{2}$. Остаётся только поставить знак четверти!
[/TIP]

[EXAMPLE title="Вычисление без таблицы"]
Найдите $\cos\frac{5\pi}{6}$, $\sin\frac{4\pi}{3}$ и $\operatorname{tg}\frac{7\pi}{4}$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. $\frac{5\pi}{6}$: знаменатель $6$ (близко к горизонтали), II четверть ($x < 0$). Значит $\cos\frac{5\pi}{6} = -\frac{\sqrt{3}}{2}$.
2. $\frac{4\pi}{3}$: знаменатель $3$ (далеко от горизонтали), III четверть ($y < 0$). Значит $\sin\frac{4\pi}{3} = -\frac{\sqrt{3}}{2}$.
3. $\frac{7\pi}{4}$: знаменатель $4$ (по модулю $1$), IV четверть (знаки $x$ и $y$ разные). Значит $\operatorname{tg}\frac{7\pi}{4} = -1$.
[/SOLUTION]

[INTERACTIVE type="math" key="trig-tab-cos" prompt="Вычислите значение $\cos\frac{2\pi}{3}$." answer="-1/2" validator="fraction" hint="Угол $\frac{2\pi}{3} = 120^\circ$ лежит во II четверти, где $\cos < 0$." explanation="Знаменатель $3$ даёт модуль косинуса $\frac{1}{2}$, а II четверть добавляет минус: $-\frac{1}{2}$."]

---

## 4. Основное тригонометрическое тождество и следствия

Точка $P(\cos\alpha; \sin\alpha)$ лежит на окружности радиуса $1$, уравнение которой $x^2 + y^2 = 1$. Подставляя $x = \cos\alpha$ и $y = \sin\alpha$, получаем главную формулу всей тригонометрии.

[THEOREM title="Основное тригонометрическое тождество (ОТТ)"]
Для любого действительного угла $\alpha$ выполняется равенство:
$$\sin^2\alpha + \cos^2\alpha = 1.$$
[/THEOREM]

Поделив обе части ОТТ на $\cos^2\alpha$ (при $\cos\alpha \ne 0$) или на $\sin^2\alpha$ (при $\sin\alpha \ne 0$), получаем важные следствия:

[FORMULA title="Следствия из основного тождества"]
$$\operatorname{tg}\alpha \cdot \operatorname{ctg}\alpha = 1 \quad (\sin\alpha \ne 0,\; \cos\alpha \ne 0),$$
$$1 + \operatorname{tg}^2\alpha = \frac{1}{\cos^2\alpha} \quad (\cos\alpha \ne 0),$$
$$1 + \operatorname{ctg}^2\alpha = \frac{1}{\sin^2\alpha} \quad (\sin\alpha \ne 0).$$
[/FORMULA]

[COMMON_MISTAKE title="Потеря знака при извлечении корня"]
Из равенства $\cos\alpha = \pm\sqrt{1 - \sin^2\alpha}$ **нельзя** автоматически брать плюс! Знак перед корнем обязательно выбирается по заданной четверти угла $\alpha$. Это одна из самых частых ошибок в задании №7.
[/COMMON_MISTAKE]

[EXAMPLE title="Нахождение функции по известной и четверти"]
Найдите $\cos\alpha$ и $\operatorname{tg}\alpha$, если $\sin\alpha = -\frac{3}{5}$ и $\alpha \in \left(\pi; \frac{3\pi}{2}\right)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. По ОТТ найдём $\cos^2\alpha$:
$$\cos^2\alpha = 1 - \left(-\frac{3}{5}\right)^2 = 1 - \frac{9}{25} = \frac{16}{25}.$$
2. Угол $\alpha \in \left(\pi; \frac{3\pi}{2}\right)$ лежит в **III четверти**, где $\cos\alpha < 0$. Поэтому берём отрицательный корень:
$$\cos\alpha = -\frac{4}{5} = -0{,}8.$$
3. Найдём тангенс:
$$\operatorname{tg}\alpha = \frac{\sin\alpha}{\cos\alpha} = \frac{-3/5}{-4/5} = \frac{3}{4} = 0{,}75.$$
[/SOLUTION]

[EXAMPLE title="Поиск косинуса по тангенсу"]
Найдите $\cos\alpha$, если $\operatorname{tg}\alpha = 2$ и $\alpha \in \left(\pi; \frac{3\pi}{2}\right)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Используем следствие $1 + \operatorname{tg}^2\alpha = \frac{1}{\cos^2\alpha}$:
$$1 + 2^2 = 5 = \frac{1}{\cos^2\alpha} \implies \cos^2\alpha = \frac{1}{5}.$$
В III четверти косинус отрицателен, поэтому $\cos\alpha = -\frac{1}{\sqrt{5}} = -\frac{\sqrt{5}}{5}$.
[/SOLUTION]

[INTERACTIVE type="math" key="trig-ott-01" prompt="Известно, что $\cos\alpha = -\frac{5}{13}$ и $\alpha \in \left(\frac{\pi}{2}; \pi\right)$. Найдите $\sin\alpha$ (в виде обыкновенной дроби)." answer="12/13" validator="fraction" hint="Во II четверти синус положителен. Вспомните пифагорову тройку $(5; 12; 13)$." explanation="$\sin^2\alpha = 1 - \frac{25}{169} = \frac{144}{169}$; во II четверти $\sin\alpha > 0$, поэтому $\sin\alpha = \frac{12}{13}$."]

---

## 5. Чётность, нечётность и периодичность

Если повернуть радиус на $+\alpha$ и на $-\alpha$, получатся две точки, симметричные относительно оси $Ox$. У них **одинаковые абсциссы** ($x$) и **противоположные ординаты** ($y$).

[THEOREM title="Чётность и периоды тригонометрических функций"]
Косинус — **чётная** функция (единственная из четырёх, которая «съедает» минус); синус, тангенс и котангенс — **нечётные** (выносят минус наружу):
$$\cos(-\alpha) = \cos\alpha,$$
$$\sin(-\alpha) = -\sin\alpha, \qquad \operatorname{tg}(-\alpha) = -\operatorname{tg}\alpha, \qquad \operatorname{ctg}(-\alpha) = -\operatorname{ctg}\alpha.$$
Наименьший положительный период $\sin x$ и $\cos x$ равен $2\pi$, а у $\operatorname{tg} x$ и $\operatorname{ctg} x$ равен $\pi$:
$$\sin(\alpha + 2\pi k) = \sin\alpha, \qquad \cos(\alpha + 2\pi k) = \cos\alpha,$$
$$\operatorname{tg}(\alpha + \pi k) = \operatorname{tg}\alpha, \qquad \operatorname{ctg}(\alpha + \pi k) = \operatorname{ctg}\alpha \qquad (k \in \mathbb{Z}).$$
[/THEOREM]

[FUNCTION_PLOT]
{"title":"Графики y = sin(x) и y = cos(x) на отрезке [-2π; 2π]","functions":[{"expression":"sin(x)","label":"y = sin(x)"},{"expression":"cos(x)","label":"y = cos(x)"}],"x_min":-6.5,"x_max":6.5,"y_min":-1.5,"y_max":1.5,"aspect":"stretch","show_intersections":true,"lines":[{"axis":"y","value":1},{"axis":"y","value":-1}]}
[/FUNCTION_PLOT]

На графике отлично видны сразу три ключевых свойства:
- Обе волны не выходят за коридор $[-1; 1]$.
- Синусоида проходит через $(0; 0)$ и симметрична относительно начала координат (нечётна), а косинусоида проходит через $(0; 1)$ и симметрична относительно оси $Oy$ (чётна).
- Графики совпадают при сдвиге на $\frac{\pi}{2}$: $\cos x = \sin\left(x + \frac{\pi}{2}\right)$ — это первая формула приведения.

[CHECKPOINT key="trig-parity-01" question="Чему равно выражение $\cos(-x) + \sin(-x)$?" options="$\cos x + \sin x$|$-\cos x - \sin x$|$\cos x - \sin x$|$-\cos x + \sin x$" answer="$\cos x - \sin x$" explanation="Косинус чётен ($\cos(-x) = \cos x$), а синус нечётен ($\sin(-x) = -\sin x$)." hint="Какая из функций «съедает» знак минус?"]

---

## 6. Формулы приведения: правило без зубрёжки

В ЕГЭ постоянно встречаются выражения вида $\sin\left(\frac{7\pi}{2} - x\right)$, $\cos\left(x - \frac{3\pi}{2}\right)$ или $\operatorname{tg}(\pi + \alpha)$. Их не нужно запоминать таблицей на 32 строчки — работает универсальное правило из двух шагов (в школах его шутливо называют **«лошадиным правилом»**: киваем головой «да» по вертикали и машем «нет» по горизонтали).

![Схема правила формул приведения](asset:reduction-formulas-scheme)
Подпись: вертикальные опорные точки ($\frac{\pi}{2}, \frac{3\pi}{2}, \dots$) меняют функцию на кофункцию; горизонтальные ($0, \pi, 2\pi, \dots$) сохраняют её.

[FORMULA title="Универсальный алгоритм формул приведения"]
1. Приведите выражение к виду $f(\text{опорный угол} \pm \alpha)$. Если внутри стоит $\alpha - \frac{3\pi}{2}$, сначала вынесите минус или добавьте период $2\pi$.
2. Посмотрите на опорную точку: если это $\frac{\pi}{2} + \pi k$ (вертикальная ось), замените функцию на кофункцию ($\sin \leftrightarrow \cos$, $\operatorname{tg} \leftrightarrow \operatorname{ctg}$). Если это $\pi k$ (горизонтальная ось) — оставьте прежнюю.
3. Мысленно считайте $\alpha$ **острым** ($0 < \alpha < \frac{\pi}{2}$), найдите четверть выражения $\text{опорный угол} \pm \alpha$ и поставьте знак **ИСХОДНОЙ** (левой!) функции в этой четверти.
[/FORMULA]

[COMMON_MISTAKE title="Смотреть знак новой функции вместо исходной"]
В примере $\cos\left(\frac{\pi}{2} + x\right)$: опорная точка $\frac{\pi}{2}$ — меняем $\cos$ на $\sin$. Угол $\frac{\pi}{2} + x$ лежит во **II четверти**. Знак смотрим **у косинуса** (он во II четверти отрицателен!), а не у синуса! Правильный ответ: $-\sin x$.
[/COMMON_MISTAKE]

[EXAMPLE title="Сложный угол больше 2π"]
Упростите $\sin\left(\frac{7\pi}{2} - x\right)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. Отбросим целый оборот $2\pi = \frac{4\pi}{2}$: $\frac{7\pi}{2} - 2\pi = \frac{3\pi}{2}$. Получаем $\sin\left(\frac{3\pi}{2} - x\right)$.
2. Опорная точка $\frac{3\pi}{2}$ лежит на вертикальной оси → меняем $\sin$ на $\cos$.
3. При остром $x$ угол $\frac{3\pi}{2} - x$ попадает в III четверть, где исходный синус отрицателен ($-$).
Ответ: $-\cos x$.
[/SOLUTION]

[EXAMPLE title="Переставленный аргумент (x стоит первым)"]
Упростите $\cos\left(x - \frac{3\pi}{2}\right)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Прибавим период $2\pi$: $x - \frac{3\pi}{2} + 2\pi = x + \frac{\pi}{2} = \frac{\pi}{2} + x$.
1. Опорная точка $\frac{\pi}{2}$ (вертикаль) → меняем $\cos$ на $\sin$.
2. Угол $\frac{\pi}{2} + x$ — II четверть, исходный косинус отрицателен ($-$).
Ответ: $-\sin x$.
*(Второй способ: воспользоваться чётностью $\cos\left(x - \frac{3\pi}{2}\right) = \cos\left(\frac{3\pi}{2} - x\right) = -\sin x$.)*
[/SOLUTION]

[EXAMPLE title="Тангенс и котангенс"]
Упростите $\operatorname{tg}\left(\frac{3\pi}{2} + \alpha\right) \cdot \sin(\pi - \alpha)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. $\operatorname{tg}\left(\frac{3\pi}{2} + \alpha\right)$: вертикаль → $\operatorname{ctg}\alpha$; IV четверть, исходный $\operatorname{tg}$ отрицателен → $-\operatorname{ctg}\alpha$.
2. $\sin(\pi - \alpha)$: горизонталь → $\sin\alpha$; II четверть, исходный $\sin$ положителен → $+\sin\alpha$.
3. Перемножим: $-\operatorname{ctg}\alpha \cdot \sin\alpha = -\frac{\cos\alpha}{\sin\alpha} \cdot \sin\alpha = -\cos\alpha$.
[/SOLUTION]

[STEP_EXERCISE key="trig-red-step" title="Раскройте формулу приведения по шагам"]
[STEP key="s1" type="input" prompt="Для $\cos\left(\frac{3\pi}{2} + x\right)$ опорная точка вертикальна. На какую функцию поменяется cos? (введите sin или cos)" answer="sin" hint="Вертикальная ось меняет функцию на кофункцию." explanation="Да, $\cos$ переходит в $\sin$."]
[STEP key="s2" type="math" prompt="В какой четверти (1, 2, 3 или 4) лежит $\frac{3\pi}{2} + x$ при остром $x$?" answer="4" validator="numeric" hint="$\frac{3\pi}{2} = 270^\circ$, прибавляем острый угол." explanation="Это IV четверть, где исходный $\cos > 0$."]
[STEP key="s3" type="input" prompt="Запишите итоговый ответ (например, -cos(x) или sin(x))." answer="sin(x)" hint="Косинус в IV четверти положителен, поэтому знак плюс." explanation="$\cos\left(\frac{3\pi}{2} + x\right) = \sin x$."]
[/STEP_EXERCISE]

[CHECKPOINT key="trig-red-01" question="Упростите выражение $\sin(\pi + x)$." options="$\sin x$|$-\sin x$|$\cos x$|$-\cos x$" answer="$-\sin x$" explanation="Точка $\pi$ на горизонтали — функция остаётся $\sin$. Угол $\pi + x$ в III четверти, где синус отрицателен." hint="Проверьте ось и знак в III четверти."]

---

## 7. Формулы суммы, двойного угла, понижения степени и суммы в произведение

Когда внутри тригонометрической функции стоят **два** угла или угол **$2\alpha$**, формул приведения уже недостаточно. Ниже — весь рабочий пакет формул профильного ЕГЭ.

[FORMULA title="Формулы сложения (суммы и разности углов)"]
$$\sin(\alpha + \beta) = \sin\alpha\cos\beta + \cos\alpha\sin\beta,$$
$$\sin(\alpha - \beta) = \sin\alpha\cos\beta - \cos\alpha\sin\beta,$$
$$\cos(\alpha + \beta) = \cos\alpha\cos\beta - \sin\alpha\sin\beta,$$
$$\cos(\alpha - \beta) = \cos\alpha\cos\beta + \sin\alpha\sin\beta,$$
$$\operatorname{tg}(\alpha \pm \beta) = \frac{\operatorname{tg}\alpha \pm \operatorname{tg}\beta}{1 \mp \operatorname{tg}\alpha\operatorname{tg}\beta}.$$
[/FORMULA]

[TIP title="Лёгкая запоминалка знаков"]
**Синус** «дружный»: он чередует функции ($\sin\cos \pm \cos\sin$) и **сохраняет знак**. **Косинус** «своеобразный»: он держится рядом с собой ($\cos\cos \mp \sin\sin$) и **меняет знак на противоположный**.
[/TIP]

Подставив $\beta = \alpha$ в формулы сложения, мы получаем самые популярные формулы экзамена — **формулы двойного угла**:

[FORMULA title="Формулы двойного угла (все три формы для cos 2α!)"]
$$\sin 2\alpha = 2\sin\alpha\cos\alpha,$$
$$\cos 2\alpha = \cos^2\alpha - \sin^2\alpha = 2\cos^2\alpha - 1 = 1 - 2\sin^2\alpha,$$
$$\operatorname{tg} 2\alpha = \frac{2\operatorname{tg}\alpha}{1 - \operatorname{tg}^2\alpha}.$$
[/FORMULA]

Обратите особое внимание на три записи $\cos 2\alpha$ — в **задании №13** выбор правильной формы за 5 секунд превращает уравнение в простое квадратное:
- Если в уравнении остался **$\cos x$**, заменяйте $\cos 2x = 2\cos^2 x - 1$.
- Если остался **$\sin x$**, заменяйте $\cos 2x = 1 - 2\sin^2 x$.
- Если нужно разложить на множители вместе с $\sin x \pm \cos x$, берите $\cos 2x = \cos^2 x - \sin^2 x = (\cos x - \sin x)(\cos x + \sin x)$.

Выражая $\cos^2\alpha$ и $\sin^2\alpha$ из формул двойного угла, получаем **формулы понижения степени** и **половинного угла**:

[FORMULA title="Понижение степени и преобразование суммы в произведение"]
$$\cos^2\alpha = \frac{1 + \cos 2\alpha}{2}, \qquad \sin^2\alpha = \frac{1 - \cos 2\alpha}{2}.$$
$$\sin\alpha \pm \sin\beta = 2\sin\frac{\alpha \pm \beta}{2}\cos\frac{\alpha \mp \beta}{2},$$
$$\cos\alpha + \cos\beta = 2\cos\frac{\alpha + \beta}{2}\cos\frac{\alpha - \beta}{2},$$
$$\cos\alpha - \cos\beta = -2\sin\frac{\alpha + \beta}{2}\sin\frac{\alpha - \beta}{2}.$$
[/FORMULA]

[EXAMPLE title="Сворачивание двойного угла в №7"]
Найдите значение выражения $\frac{12\sin 19^\circ \cos 19^\circ}{\sin 38^\circ}$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Заметим, что $38^\circ = 2 \cdot 19^\circ$. Выделим $2\sin 19^\circ\cos 19^\circ = \sin 38^\circ$ в числителе:
$$\frac{6 \cdot (2\sin 19^\circ\cos 19^\circ)}{\sin 38^\circ} = \frac{6\sin 38^\circ}{\sin 38^\circ} = 6.$$
[/SOLUTION]

[EXAMPLE title="Выбор правильной формы cos 2α"]
Найдите $\cos 2\alpha$, если $\sin\alpha = -0{,}6$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Четверть не указана — но она и не нужна! Берём формулу, зависящую только от синуса:
$$\cos 2\alpha = 1 - 2\sin^2\alpha = 1 - 2 \cdot (-0{,}6)^2 = 1 - 2 \cdot 0{,}36 = 1 - 0{,}72 = 0{,}28.$$
[/SOLUTION]

[EXAMPLE title="Применение формулы сложения"]
Вычислите $\cos 75^\circ$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
Представим $75^\circ = 45^\circ + 30^\circ$:
$$\cos(45^\circ + 30^\circ) = \cos 45^\circ\cos 30^\circ - \sin 45^\circ\sin 30^\circ = \frac{\sqrt{2}}{2}\cdot\frac{\sqrt{3}}{2} - \frac{\sqrt{2}}{2}\cdot\frac{1}{2} = \frac{\sqrt{6} - \sqrt{2}}{4}.$$
[/SOLUTION]

[CHECKPOINT key="trig-double-01" question="Какая формула верна для $\cos 2\alpha$?" options="$2\sin^2\alpha - 1$|$1 - 2\sin^2\alpha$|$2\sin\alpha\cos\alpha$|$1 + 2\cos^2\alpha$" answer="$1 - 2\sin^2\alpha$" explanation="Из $\cos^2\alpha - \sin^2\alpha$ и $\cos^2\alpha = 1 - \sin^2\alpha$ получаем $1 - 2\sin^2\alpha$." hint="Подставьте $\alpha = 0$: должно получиться $1$."]

[INTERACTIVE type="math" key="trig-double-calc" prompt="Вычислите $\cos 2\alpha$, если $\cos\alpha = 0{,}8$ (ответ в виде десятичной дроби или обыкновенной дроби)." answer="0.28" validator="numeric" hint="Используйте $\cos 2\alpha = 2\cos^2\alpha - 1$." explanation="$2 \cdot 0{,}64 - 1 = 1{,}28 - 1 = 0{,}28$."]

[STEP_EXERCISE key="trig-double-step" title="Найти sin 2α по известному cos α и четверти"]
[STEP key="s1" type="math" prompt="Дано $\cos\alpha = -\frac{4}{5}$ и $\alpha \in \left(\pi; \frac{3\pi}{2}\right)$. Чему равен $\sin\alpha$?" answer="-3/5" validator="fraction" hint="В III четверти синус отрицателен." explanation="$\sin^2\alpha = 1 - \frac{16}{25} = \frac{9}{25}$, в III четверти $\sin\alpha = -\frac{3}{5}$."]
[STEP key="s2" type="math" prompt="Теперь вычислите $\sin 2\alpha = 2\sin\alpha\cos\alpha$ (в виде дроби)." answer="24/25" validator="fraction" hint="Минус на минус даёт плюс!" explanation="$2 \cdot \left(-\frac{3}{5}\right) \cdot \left(-\frac{4}{5}\right) = \frac{24}{25}$."]
[/STEP_EXERCISE]

---

## 8. Обратные тригонометрические функции

Иногда значение $\sin\alpha$ или $\cos\alpha$ известно, но угол нетабличный — например, $\sin x = \frac{1}{3}$ или $\cos x = -\frac{2}{5}$. Чтобы точно записать такие углы, вводят обратные функции: $\arcsin a$, $\arccos a$, $\operatorname{arctg} a$, $\operatorname{arcctg} a$.

[DEFINITION title="Области значений обратных функций"]
1. $\arcsin a$ — это единственный угол из **правой** половины окружности $\left[-\frac{\pi}{2}; \frac{\pi}{2}\right]$, синус которого равен $a$ ($|a| \le 1$).
2. $\arccos a$ — это единственный угол из **верхней** половины окружности $[0; \pi]$, косинус которого равен $a$ ($|a| \le 1$).
3. $\operatorname{arctg} a$ — это единственный угол из $\left(-\frac{\pi}{2}; \frac{\pi}{2}\right)$, тангенс которого равен $a$ ($a \in \mathbb{R}$).
4. $\operatorname{arcctg} a$ — это единственный угол из $(0; \pi)$, котангенс которого равен $a$ ($a \in \mathbb{R}$).
[/DEFINITION]

Почему выбраны именно такие половинки окружности? Потому что на каждом из этих отрезков соответствующая функция пробегает **все свои значения ровно по одному разу** (строго монотонна).

[FORMULA title="Отрицательные аргументы обратных функций"]
$$\arcsin(-a) = -\arcsin a, \qquad \operatorname{arctg}(-a) = -\operatorname{arctg} a,$$
$$\arccos(-a) = \pi - \arccos a, \qquad \operatorname{arcctg}(-a) = \pi - \operatorname{arcctg} a.$$
[/FORMULA]

[COMMON_MISTAKE title="Путать arccos(-a) и -arccos(a)"]
Угол $\arccos(-a)$ **никогда** не бывает отрицательным! Например, $\arccos\left(-\frac{1}{2}\right) = \pi - \frac{\pi}{3} = \frac{2\pi}{3}$, а не $-\frac{\pi}{3}$ (ведь $\cos\left(-\frac{\pi}{3}\right) = +\frac{1}{2}$!).
[/COMMON_MISTAKE]

| Функция | Область определения | Область значений | Отрицательный аргумент |
|---|---|---|---|
| $\arcsin a$ | $[-1; 1]$ | $\left[-\frac{\pi}{2}; \frac{\pi}{2}\right]$ | $-\arcsin a$ |
| $\arccos a$ | $[-1; 1]$ | $[0; \pi]$ | $\pi - \arccos a$ |
| $\operatorname{arctg} a$ | $\mathbb{R}$ | $\left(-\frac{\pi}{2}; \frac{\pi}{2}\right)$ | $-\operatorname{arctg} a$ |
| $\operatorname{arcctg} a$ | $\mathbb{R}$ | $(0; \pi)$ | $\pi - \operatorname{arcctg} a$ |

[EXAMPLE title="Вычисление обратных функций"]
Найдите $\arcsin\left(-\frac{\sqrt{2}}{2}\right) + \arccos\left(-\frac{\sqrt{3}}{2}\right) + \operatorname{arctg}(-1)$.
[/EXAMPLE]
[SOLUTION title="Показать решение"]
1. $\arcsin\left(-\frac{\sqrt{2}}{2}\right) = -\arcsin\frac{\sqrt{2}}{2} = -\frac{\pi}{4}$.
2. $\arccos\left(-\frac{\sqrt{3}}{2}\right) = \pi - \arccos\frac{\sqrt{3}}{2} = \pi - \frac{\pi}{6} = \frac{5\pi}{6}$.
3. $\operatorname{arctg}(-1) = -\operatorname{arctg} 1 = -\frac{\pi}{4}$.
Складываем: $-\frac{\pi}{4} + \frac{5\pi}{6} - \frac{\pi}{4} = \frac{5\pi}{6} - \frac{\pi}{2} = \frac{2\pi}{6} = \frac{\pi}{3}$.
[/SOLUTION]

[CHECKPOINT key="trig-arc-01" question="Чему равно $\arccos\left(-\frac{\sqrt{2}}{2}\right)$?" options="$-\frac{\pi}{4}$|$\frac{\pi}{4}$|$\frac{3\pi}{4}$|$\frac{5\pi}{4}$" answer="$\frac{3\pi}{4}$" explanation="Используем $\arccos(-a) = \pi - \arccos a$: $\pi - \frac{\pi}{4} = \frac{3\pi}{4} \in [0; \pi]$." hint="Область значений $\arccos$ — это $[0; \pi]$ (верхняя половина окружности)."]

[CHECKPOINT key="trig-arc-02" question="Какое из утверждений верно для $\arcsin\frac{1}{3}$?" options="Лежит в I четверти, ближе к $0$, чем к $\frac{\pi}{6}$|Лежит в I четверти, больше $\frac{\pi}{6}$|Лежит во II четверти|Не существует" answer="Лежит в I четверти, ближе к $0$, чем к $\frac{\pi}{6}$" explanation="Поскольку $0 < \frac{1}{3} < \frac{1}{2} = \sin\frac{\pi}{6}$, угол лежит между $0$ и $\frac{\pi}{6}$." hint="Сравните $\frac{1}{3}$ с табличным значением $\sin\frac{\pi}{6} = \frac{1}{2}$."]

[INTERACTIVE type="math" key="trig-arc-sum" prompt="Вычислите $\frac{1}{\pi}\left(\arccos(-1) + \arcsin(1)\right)$ (введите дробь)." answer="3/2" validator="fraction" hint="$\arccos(-1) = \pi$, $\arcsin(1) = \frac{\pi}{2}$." explanation="$\pi + \frac{\pi}{2} = \frac{3\pi}{2}$, делим на $\pi$ и получаем $\frac{3}{2}$."]

[TRY title="Контрольные вопросы для самопроверки"]
1. Найдите четверть и значение $\sin\alpha$, если $\cos\alpha = \frac{12}{13}$ и $\alpha \in \left(\frac{3\pi}{2}; 2\pi\right)$.
2. Упростите $\frac{\cos(\pi + x) \cdot \sin\left(\frac{\pi}{2} + x\right)}{\operatorname{tg}\left(\frac{3\pi}{2} - x\right)}$.
3. Вычислите $\sin 15^\circ$ через $\sin(45^\circ - 30^\circ)$.
4. Выразите $\sin^2 x$ через $\cos 2x$ и вычислите $\sin^2\frac{\pi}{8}$.
5. Сравните $\arcsin\frac{2}{5}$ и $\frac{\pi}{6}$ (подсказка: сравните $\frac{2}{5}$ и $\frac{1}{2}$).
[/TRY]

---

## 9. Живая практика из банка официальных задач ЕГЭ

Закрепите тему на реальных официальных заданиях профильного ЕГЭ (№7 — преобразование тригонометрических выражений, №13 — развёрнутые тригонометрические уравнения):

[PRACTICE_TASK id="10059"]

[PRACTICE_TASK id="10019"]

[PRACTICE_TASK id="10053"]

[PRACTICE_TASK id="10081"]

[SUMMARY title="Итог модуля"]
Вся тригонометрия опирается на одну визуальную модель: единичную окружность, где $x = \cos\alpha$ и $y = \sin\alpha$. Вы освоили радианы и обороты $2\pi k$, знаки по четвертям, симметрию табличных углов, основное тождество со следствиями, чётность и периодичность, формулы приведения, сложения, двойного угла, понижения степени и обратные функции $\arcsin, \arccos, \operatorname{arctg}, \operatorname{arcctg}$. Эти навыки напрямую используются во всех следующих модулях раздела: №6, №7 и №13.
[/SUMMARY]
