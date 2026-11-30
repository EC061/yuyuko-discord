import type { Line, Tone } from "./types";

export const SHIP_CRUISER: Record<Tone, Line[]> = {
  positive: [
    // Fire support, HE spam & setting fires
    {
      zh: "巡洋这把火力支援拉满，对面战列甲板就没熄过火。",
      en: "Relentless fire support—red BBs spent the whole match on fire.",
    },
    {
      zh: "{ship}一通狂洗，对面大船损管交完直接绝望。",
      en: "{ship} baited their DCP and stacked perma-fires for days.",
    },
    {
      zh: "全程高能纵火，对面战列见了你都想掉头跑路。",
      en: "Pure arsonist energy—red battleships wanted zero smoke with you.",
    },
    {
      zh: "这HE洗得对面头皮发麻，甲板烧烤摊开得太专业了。",
      en: "That HE spam turned the enemy frontline into a floating BBQ.",
    },
    {
      zh: "主炮节奏稳得一批，持续输出硬是把敌方推线磨碎了。",
      en: "Nonstop DPM completely chewed through the red team's push.",
    },
    {
      zh: "{ship}火力压制太凶，对面刚露头就被洗掉半管血。",
      en: "{ship} kept the pressure dialed to eleven on every red peek.",
    },
    {
      zh: "点完一把火立马转火下一艘，这纵火效率真绝了。",
      en: "Set a fire, swap targets, repeat—textbook cruiser farming.",
    },
    {
      zh: "对面刚修完火你就补上双火，心理防线直接干碎。",
      en: "Double perma-fire right after their DCP ran out—pure cruelty.",
    },
    {
      zh: "巡洋输出像暴雨一样不停歇，战列大哥看了都安心。",
      en: "Your shells rained down nonstop while your BBs pushed in peace.",
    },
    {
      zh: "{ship}这波洗甲板太舒服，对面想卖头根本站不住脚。",
      en: "{ship} roasted every bow-in BB until they had to bail out.",
    },
    {
      zh: "弹种切得飞快，该洗HE洗得痛快，露腰子立马换AP抽。",
      en: "Crisp ammo swaps—HE on angled bows, AP straight into broadsides.",
    },
    {
      zh: "一轮轮主炮压得对面喘不过气，火力网织得密不透风。",
      en: "You kept a wall of shells in the air and choked their whole push.",
    },
    {
      zh: "这把{ship}化身人形纵火犯，对面损管CD根本转不过来。",
      en: "{ship} went full pyromaniac and fried their damage control.",
    },
    {
      zh: "抓残血收人头毫不手软，关键时候总能补上致命一轮。",
      en: "Clean focus fire on low-HP ships—you closed out kills fast.",
    },
    {
      zh: "对面大船刚进射程就开始掉血，这压制力没谁了。",
      en: "Red BBs started melting the second they crossed into your range.",
    },
    {
      zh: "这轮齐射刚好抓到对面侧身，巡洋AP也能抽得人怀疑人生。",
      en: "Caught them flat broadside—cruiser AP still slaps hard.",
    },
    {
      zh: "输出环境找得贼刁钻，全场都在舒服地收割血量。",
      en: "Found the juiciest farming angles and cashed in all game.",
    },
    {
      zh: "谁敢冒头就先吃你三轮，这片海域的火力话语权全归你。",
      en: "Anyone who poked out ate three salvos—you owned that firing lane.",
    },
    {
      zh: "{ship}的炮管估计都打红了，每一发都落在了对面痛点上。",
      en: "{ship}'s barrels must be glowing red from all that sustained DPM.",
    },
    {
      zh: "对面以为能硬顶推进，结果半路就被你活活烧穿。",
      en: "They thought they could tank the push, then burned to the waterline.",
    },
    {
      zh: "持续掉血的压力给足了，队友收割起来简直不要太轻松。",
      en: "Constant chip damage softened everyone up for easy team kills.",
    },
    {
      zh: "这波交叉火力架得漂亮，对面往哪边摆角都得挨打。",
      en: "Nasty crossfire setup—red team had no good angle left to take.",
    },

    // Radar & hydro plays
    {
      zh: "这波雷达开得堪称教科书，烟里老六一个都没跑掉。",
      en: "Textbook radar timing—not a single smoke camper got away.",
    },
    {
      zh: "{ship}卡点拉雷达太准了，直接把对面小船照成透明人。",
      en: "{ship} popped radar on cue and lit up the enemy DD wide open.",
    },
    {
      zh: "一脚雷达下去全队集火，这波配合赏心悦目。",
      en: "One clutch radar, instant team focus fire—chef's kiss.",
    },
    {
      zh: "水听开得太及时了，整排雷墙全亮出来保了大船一命。",
      en: "Clutch hydro lit up the whole torp wall and saved your BBs.",
    },
    {
      zh: "雷达不贪不急，专挑对面进点拉烟那一刻按，顶级理解。",
      en: "Patient radar discipline—waited for the cap smoke, then sprung the trap.",
    },
    {
      zh: "{ship}往点边一停，光靠雷达威慑就让对面驱逐不敢进圈。",
      en: "Just {ship} parking near the cap kept red DDs terrified to enter.",
    },
    {
      zh: "水听一开，对面隐身雷阵瞬间变成免费预警系统。",
      en: "Hydro went up and turned their torp soup into free early warning.",
    },
    {
      zh: "雷达亮人、主炮跟进，一条龙服务把点位彻底控死。",
      en: "Radar spot into instant salvo—locked that cap down cold.",
    },
    {
      zh: "这波反烟雷达抓得太死，对面蹲烟洗人的算盘彻底落空。",
      en: "Shut down their smoke farmer with one brutal radar activation.",
    },
    {
      zh: "提前开水听帮队友探雷，这种工具人意识真让人感动。",
      en: "Proactive hydro screening for the flank—true team-player stuff.",
    },
    {
      zh: "{ship}把消耗品用出了艺术感，雷达水听每次都值回票价。",
      en: "{ship} squeezed maximum value out of every radar and hydro charge.",
    },
    {
      zh: "进点前先捏好水听，对面丢过来的雷全被稳稳扭掉。",
      en: "Popped hydro before pushing in and danced through every torp.",
    },
    {
      zh: "雷达覆盖面积卡得刚好，点里点外都在你掌控之中。",
      en: "Parked at the exact sweet spot where radar blanketed the whole cap.",
    },
    {
      zh: "关键残局一个雷达直接抓出翻盘点，这意识太老道了。",
      en: "Late-game radar spotted the sneaky flanker and sealed the win.",
    },
    {
      zh: "对面拉烟以为稳了，结果你的雷达准时送来死亡照明。",
      en: "They smoked up thinking they were safe—your radar said otherwise.",
    },
    {
      zh: "水听亮雷加雷达抓人，这把功能性直接拉爆。",
      en: "Spotting torps with hydro and DDs with radar—peak utility cruiser.",
    },
    {
      zh: "{ship}这雷达简直是对面小船的噩梦，一按就有人回港。",
      en: "Every time {ship} hit radar, a red destroyer booked a trip to port.",
    },
    {
      zh: "水听护航做得贼到位，自家战列推线连一发雷都没吃。",
      en: "Hydro escort kept your battleships completely torp-free on the push.",
    },
    {
      zh: "精准把控雷达CD，对面刚敢探头就被你二度点名。",
      en: "Tracked your radar cooldown and caught them peeking a second time.",
    },
    {
      zh: "这波进山卡雷达太稳了，零伤白嫖对面一个关键点位。",
      en: "Safe island radar play that won the cap without bleeding HP.",
    },

    // Hunting DDs
    {
      zh: "见着驱逐就往死里打，你就是这条线的专业捉驱逐大师。",
      en: "Certified DD hunter—red destroyers had nowhere to hide on your flank.",
    },
    {
      zh: "{ship}盯死对面驱逐不放，把对方视野直接打成瞎子。",
      en: "{ship} deleted their destroyers and blinded the entire red team.",
    },
    {
      zh: "小船刚亮一秒你就精准砸中，这预判提前量太狠了。",
      en: "Snapped onto a brief DD spot with nasty lead—huge chunk taken off.",
    },
    {
      zh: "帮自家驱逐撑腰撑得太到位，点内狗斗对面根本没法玩。",
      en: "Backed up your friendly DD so hard the enemy never stood a chance.",
    },
    {
      zh: "对面驱逐想偷雷，结果被你追着轰出十公里外。",
      en: "Red DD tried a torp run and got chased ten clicks out of the cap.",
    },
    {
      zh: "优先集火敌方驱逐的意识拉满，赢面就是这么打出来的。",
      en: "Shooting DDs first wins games, and you nailed that assignment.",
    },
    {
      zh: "{ship}一轮齐射直接打残满血小船，对面当场交烟跑路。",
      en: "One {ship} salvo chunked a full-HP DD straight into panic smoke.",
    },
    {
      zh: "点位争夺你寸步不让，把敌方驱逐逼得连圈边都不敢摸。",
      en: "You contested the cap so hard red DDs wouldn't even touch the ring.",
    },
    {
      zh: "抓驱逐稳准狠，对面小船一露头就被你安排得明明白白。",
      en: "Clinical DD removal—every spot turned into massive damage on them.",
    },
    {
      zh: "自家驱逐这把打得最爽，全靠你这个巡洋爸爸在后面兜底。",
      en: "Your friendly DD had an easy match with you watching their back.",
    },
    {
      zh: "这波反潜反驱逐都在线，对面隐身单位全在你手里吃瘪。",
      en: "Stealth ships had a miserable time trying to operate anywhere near you.",
    },
    {
      zh: "小船残血想逃，你一轮超远预判直接送它回港，帅呆了。",
      en: "Led a fleeing low-HP DD at max range and nailed the finishing blow.",
    },
    {
      zh: "{ship}把驱逐克星四个字写脸上了，控场能力无敌。",
      en: "{ship} lived up to the DD-killer title and ran the whole flank.",
    },
    {
      zh: "对面小船每次想抢点都被你打断，心态估计早崩了。",
      en: "Reset their cap attempt over and over until the red DD tilted out.",
    },

    // AA cover & escorting
    {
      zh: "防空网拉得密不透风，对面航母飞机进圈就是有来无回。",
      en: "Set up a brutal no-fly zone—red CV planes went in and never came back.",
    },
    {
      zh: "{ship}化身移动防空堡垒，黑云糊脸糊得航母直接换路。",
      en: "{ship} threw up so much flak the red carrier packed up and left.",
    },
    {
      zh: "这把防空伞撑得太稳，队友头顶一片晴空万里。",
      en: "Rock-solid AA umbrella kept the skies crystal clear for your squad.",
    },
    {
      zh: "主动靠过去给残血队友拉防空，这大局观真没得挑。",
      en: "Slid over to lend AA cover to a low-HP teammate—elite awareness.",
    },
    {
      zh: "对面航母来一波掉一队，最后干脆绕着你十公里走。",
      en: "Red CV lost a full squad on entry and avoided you the rest of the match.",
    },
    {
      zh: "防空弹幕一开满天烟花，对面机库直接被打到见底。",
      en: "Popped DFAA and turned the sky into fireworks—their hangar is empty.",
    },
    {
      zh: "{ship}把护航防空做到极致，对面空袭根本摸不到主力。",
      en: "{ship}'s AA escort shut down every strike before it reached the fleet.",
    },
    {
      zh: "黑云走位预判贼准，航母投完这波直接怀疑人生。",
      en: "Shredded their squadron before drop—that carrier felt the pain.",
    },
    {
      zh: "有你这把防空大伞罩着，自家战列终于能安心输出了。",
      en: "Your AA bubble let friendly BBs brawl without getting farmed by planes.",
    },
    {
      zh: "天上飞机来多少收多少，这波防空刷得比打船还解压。",
      en: "Swatted planes out of the sky like flies—so satisfying to watch.",
    },
    {
      zh: "对面航母头铁硬冲你的防空圈，结果连投弹机会都没见到。",
      en: "Red CV tried to brute-force your AA bubble and got wiped mid-approach.",
    },
    {
      zh: "护航意识在线，防空和火力两手抓，真·全能巡洋。",
      en: "Balanced escort AA and gunfire seamlessly—complete cruiser gameplay.",
    },
    {
      zh: "{ship}往阵型中段一摆，直接把这片空域划成禁飞区。",
      en: "Anchored mid-fleet in {ship} and declared the whole sector a no-fly zone.",
    },
    {
      zh: "对面飞机刚进中圈就哗哗往下掉，防空火力太顶了。",
      en: "Planes started evaporating the instant they hit your mid-range aura.",
    },

    // Kiting, dodging & open-water plays
    {
      zh: "公海拖刀扭得跟泥鳅一样，对面三艘船打你全在打水花。",
      en: "Open-water kiting like a greased eel—three red ships hit nothing but spray.",
    },
    {
      zh: "{ship}这波加减速加外切太丝滑，战列齐射全从船尾擦过。",
      en: "Silky throttle jukes in {ship}—BB salvos splashed harmlessly astern.",
    },
    {
      zh: "拖刀风筝玩出花了，边退边洗硬是把追兵全拖死在半路。",
      en: "Masterclass kiting—bled the chasing flank dry while backing away.",
    },
    {
      zh: "这身法简直自带闪避光环，对面瞄半天全给你空了。",
      en: "Dodge game on another level—red team wasted salvo after salvo on water.",
    },
    {
      zh: "劣势路一人拖住对面半支舰队，这拉扯含金量太高了。",
      en: "Held a weak flank solo and stalled half the red fleet—massive value.",
    },
    {
      zh: "加减速节奏把对面炮手晃晕了，公海起舞真有一套。",
      en: "Juked their gunners dizzy with crisp speed changes in open water.",
    },
    {
      zh: "{ship}在公海边扭边烧，对面追也追不上、打也打不中。",
      en: "{ship} kited and farmed nonstop—too fast to catch, too wiggly to hit.",
    },
    {
      zh: "每次齐射落点都差你半个船身，这预判躲炮真是绝活。",
      en: "Every incoming salvo landed a ship-length short—pure dodge artistry.",
    },
    {
      zh: "靠风筝走位吸走了成吨火力，给另一路队友争取了大把时间。",
      en: "Kited and soaked tons of attention so the other flank could steamroll.",
    },
    {
      zh: "拖刀距离卡得死死的，灭点回血再出来接着恶心对面。",
      en: "Managed concealment at kiting range—went dark, healed up, farmed again.",
    },
    {
      zh: "公海巡洋玩成不死小强，血条见底还能扭着把人烧死。",
      en: "Refused to sink on a sliver of HP and still burned down the chasers.",
    },
    {
      zh: "走位风骚还不贪炮，该灭点就果断停火，老油条打法。",
      en: "Smart trigger discipline—went dark when focused instead of getting greedy.",
    },
    {
      zh: "{ship}这扭炮弹的功力，对面战列炮手鼠标都要砸烂了。",
      en: "{ship} dodged so many salvos the red BB players probably raged.",
    },
    {
      zh: "边撤退边把追击的大船点成火炬，这才是巡洋拖刀的精髓。",
      en: "Turned the chasing battleships into floating torches on the retreat.",
    },
    {
      zh: "残血风筝还能反杀追兵，这心理素质和操作双在线。",
      en: "Kited on low health and still flipped the duel on your pursuer—ice cold.",
    },
    {
      zh: "公海拉扯空间感极强，始终把交战距离攥在自己手里。",
      en: "Dictated the engagement range all game with clean open-water spacing.",
    },

    // Island-hugging, positioning, AP punishes & clutch plays
    {
      zh: "卡山卡得跟长在岛上一样，对面看不见你还得白挨洗。",
      en: "Hugged that island like a second hull and farmed red team for free.",
    },
    {
      zh: "{ship}挑的山头绝了，高抛弹道隔山打牛把对面洗懵了。",
      en: "{ship} picked the dream waifu island and lobbed rainbows over the ridge.",
    },
    {
      zh: "找山、卡点、拉交叉，每一步走位都像提前看过剧本。",
      en: "Island cover, cap pressure, crossfire—every move looked scripted.",
    },
    {
      zh: "山后白嫖还不恋战，一看苗头不对提前转场，太稳健了。",
      en: "Farmed safely behind the island and rotated out before getting trapped.",
    },
    {
      zh: "这波卡山位置既能支援点内又能躲战列，地形大师实锤。",
      en: "Used the island to block BB crossfires while still owning the cap.",
    },
    {
      zh: "借山挡住大船视线，专心单吃对面巡洋，细节拉满。",
      en: "Isolated the 1v1 behind hard cover and completely outplayed them.",
    },
    {
      zh: "{ship}绕侧拉出的交叉火力太致命，对面瞬间腹背受敌。",
      en: "{ship} swung wide for a brutal crossfire that cracked their defense.",
    },
    {
      zh: "近战狗斗毫不虚，摆好齐射角硬生生把对面巡洋按着打。",
      en: "Kept a tight autobounce angle in the brawl and won the cruiser duel.",
    },
    {
      zh: "对面巡洋敢露侧身，你反手几发核心直接教他做人。",
      en: "Red cruiser showed flat side and you slapped them straight with citadels.",
    },
    {
      zh: "这把转场时机抓得贼好，哪边缺火力你第一时间就到位。",
      en: "Spot-on map rotations—you showed up with firepower wherever it mattered.",
    },
    {
      zh: "残局稳住血量控住点位，冷静得不像打野队的。",
      en: "Kept your cool in the endgame, saved HP, and locked down the objective.",
    },
    {
      zh: "卡山偷袭这手太老六了，对面转过山角直接吃满全套。",
      en: "Filthy island ambush—red ship rounded the corner straight into a full salvo.",
    },
    {
      zh: "{ship}全场进退有度，该怂就卡山、该冲就压线，太懂巡洋了。",
      en: "{ship} knew when to hug cover and when to push—high-IQ cruiser play.",
    },
    {
      zh: "卖头卡山纹丝不动，硬靠一艘巡洋把整条走廊钉死了。",
      en: "Held bow-in by the rock and single-handedly slammed that corridor shut.",
    },
    {
      zh: "切AP偷袭对面巡洋一发入魂，这炮术真让人喊666。",
      en: "Swapped to AP and dev-struck an enemy cruiser—absolute cinema.",
    },
    {
      zh: "保血能力一流，活到后期才是巡洋最恐怖的时刻。",
      en: "Conserved HP early and became an absolute monster in the late game.",
    },
    {
      zh: "队友推进时你在侧翼补伤害，配合默契得像多年老车队。",
      en: "Backed up the team push from the flank like a practiced division.",
    },
    {
      zh: "地形利用满分，把每一座小岛都变成了你的免费装甲板。",
      en: "Turned every island on the map into free extra armor plating.",
    },
    {
      zh: "{ship}这局把巡洋万金油的精髓全打出来了，攻守兼备。",
      en: "{ship} showed why cruisers are the ultimate Swiss Army knife.",
    },
    {
      zh: "先清驱逐再洗战列，目标优先级清清楚楚，一看就是老手。",
      en: "Cleared DDs first, then farmed BBs—veteran target priority all match.",
    },
    {
      zh: "卡点支援两不误，这种靠谱巡洋谁排到谁偷着乐。",
      en: "Utility, damage, and positioning—the exact cruiser everyone wants on green team.",
    },
    {
      zh: "这把对线把对面巡洋打得抬不起头，纯纯的对位压制。",
      en: "Completely outclassed your opposite cruiser in every single trade.",
    },
    {
      zh: "进可压点抢节奏，退可拖刀保输出，这局节奏全在你手里。",
      en: "Pushed when ahead, kited when pressured—you controlled the tempo.",
    },
    {
      zh: "利用烟雾和岛屿无缝衔接，打得对面连你影子都摸不着。",
      en: "Chained islands and smoke so cleanly red team never got a clean shot.",
    },
    {
      zh: "{ship}这把存在感爆棚，每条战线都能看到你的关键支援。",
      en: "{ship} had massive map presence and swung fights across the board.",
    },
    {
      zh: "齐射角拿捏得恰到好处，跳弹声听得对面大船血压飙升。",
      en: "Angled just right to bait bounces and tilt enemy battleship gunners.",
    },
    {
      zh: "最后关头顶着炮火强行续点，这波巡洋担当必须点赞。",
      en: "Held the cap under heavy fire in the clutch—pure ice in your veins.",
    },
    {
      zh: "不仅自己打得爽，还把整条线的节奏都盘活了，厉害。",
      en: "Didn't just pad damage—you unlocked the whole flank for your team.",
    },
    {
      zh: "卡山盲射都能命中烟里目标，这预判简直开了透视。",
      en: "Blind-fired into smoke from cover and still landed hits—big brain aim.",
    },
    {
      zh: "{ship}完美诠释了什么叫核心辅攻，稳健又致命。",
      en: "{ship} delivered textbook support play—steady, smart, and lethal.",
    },
  ],
  negative: [
    // Broadsiding & getting citadeled / dev struck
    {
      zh: "侧面一露直接一发入魂，下次转向记得先灭点再动啊。",
      en: "Showed flat broadside and got dev-struck—go dark before you turn next time.",
    },
    {
      zh: "{ship}大侧面正对着对面战列，核心区差点被掏成筛子。",
      en: "{ship} gave red BBs a full broadside—your citadel was wide open for business.",
    },
    {
      zh: "巡洋最忌公海亮着大掉头，刚才那轮AP直接送回港了。",
      en: "Turning broadside while spotted is a free ticket back to port—wait to go dark.",
    },
    {
      zh: "这波漏肚子漏得太彻底，对面战列连瞄准镜都不用微调。",
      en: "Gave them such a flat angle their BB didn't even have to aim hard.",
    },
    {
      zh: "满血瞬间蒸发，记住对面大船装填好了就千万别横船。",
      en: "From full HP to port in one salvo—track BB reloads before you swing out.",
    },
    {
      zh: "{ship}的装甲纸一样薄，齐射角贪多了迟早被抽核心。",
      en: "{ship}'s armor won't forgive greedy broadsides—keep it angled.",
    },
    {
      zh: "为了多开一座后炮塔结果把腰子卖了，这波换血血亏。",
      en: "Swung out for the rear turrets and traded half your HP for one salvo.",
    },
    {
      zh: "对面战列盯着你半天了，你一横船刚好送上免费核心。",
      en: "Red BB waited patiently for your turn and collected a free dev strike.",
    },
    {
      zh: "公海转身前先看小地图，侧面还有大船架着枪口呢。",
      en: "Check the minimap before turning—there was a BB waiting on the crossfire.",
    },
    {
      zh: "核心区报警器响个不停，下次多摆点角度让炮弹跳一跳。",
      en: "Your citadel alarm was working overtime—angle in and bounce a few.",
    },
    {
      zh: "{ship}被一轮带走太伤了，其实停火等20秒灭点就能安全掉头。",
      en: "Tough dev strike in {ship}—hold fire for 20 seconds to turn safely in stealth.",
    },
    {
      zh: "露侧身赌对面散布不好，结果人家给了你一发入魂套餐。",
      en: "Bet on red team's dispersion while flat broadside and lost the gamble.",
    },
    {
      zh: "这波转弯直接把船腹亮给全图，不吃核心都对不起对面。",
      en: "Flashed your broadside to the whole red fleet—hard to survive that one.",
    },
    {
      zh: "巡洋在战列面前千万别贪齐射，少打一轮总比回港强。",
      en: "Never get greedy for full salvos in front of BBs—staying alive deals more damage.",
    },
    {
      zh: "刚出山角就把侧面送了出去，探头前最好先摆好防御角。",
      en: "Poked around the island flat-footed—pre-angle before clearing cover.",
    },
    {
      zh: "{ship}这一波属于主动给对面刷毁灭打击成就，下次护好腰子。",
      en: "{ship} practically handed them a Devastating Strike medal—protect that belt.",
    },
    {
      zh: "两门前炮够打就行，硬拧屁股出后炮结果被抽到残废。",
      en: "Using just the front guns beats swinging broadside and eating citadels.",
    },
    {
      zh: "对面大船刚亮你就横向加速，这波走位等于给AP铺红毯。",
      en: "Accelerated flat across a spotted BB—rolled out the red carpet for AP.",
    },
    {
      zh: "侧面装甲扛不住战列主炮的，养成随时观察炮口朝向的习惯。",
      en: "Cruiser plating melts to BB AP—watch where their turrets are pointing.",
    },
    {
      zh: "这把脆得像块饼干，核心吃太多说明走位角度太耿直了。",
      en: "Crumbled like a cracker—way too many citadels from sailing flat.",
    },
    {
      zh: "出烟那一瞬间刚好横着船，直接被预判盲射抽了个大窟窿。",
      en: "Drifted out of smoke broadside and caught a nasty blind-fire citadel.",
    },
    {
      zh: "{ship}要学会用拖刀角换血，站着让人打侧面实在太吃亏。",
      en: "Kite away at an angle in {ship} instead of taking shells on the belt.",
    },
    {
      zh: "光顾着盯面前那艘船，侧翼架炮的战列一轮就把你送走了。",
      en: "Tunnel-visioned the ship ahead and ate a crossfire dev strike from the flank.",
    },
    {
      zh: "开局没几分钟就回港看海，露侧面这毛病得赶紧改改。",
      en: "Back to port way too early—kick the broadside habit and you'll live twice as long.",
    },
    {
      zh: "别拿巡洋的腰子去测试战列穿深，测试结果通常很惨烈。",
      en: "Stop stress-testing battleship penetration with your broadside.",
    },
    {
      zh: "卡山没卡严实把屁股露在外面，结果被斜角一发捅穿核心。",
      en: "Left your stern poking past the island and got citadeled right through it.",
    },
    {
      zh: "这波为了躲雷硬拐出大侧面，雷是躲了但战列炮全吃满了。",
      en: "Turned flat to dodge torps and ate a full BB salvo instead—pick the cheaper hit.",
    },
    {
      zh: "{ship}这波暴毙有点冤，早两秒收油打舵说不定就躲过去了。",
      en: "Rough insta-pop in {ship}—braking and turning two seconds sooner saves you.",
    },

    // Sailing in a straight line
    {
      zh: "一路走直线连舵都不打一下，对面炮手笑得合不拢嘴。",
      en: "Sailed in a dead straight line—red gunners didn't even have to adjust aim.",
    },
    {
      zh: "{ship}定速巡航开得太稳，连雷带炮全按着提前量精准命中。",
      en: "{ship} was on cruise control—every shell and torp landed right on the lead.",
    },
    {
      zh: "巡洋开起来得像条蛇，匀速走直线简直是移动靶标。",
      en: "Cruisers need to wiggle—cruising at steady speed makes you a shooting gallery.",
    },
    {
      zh: "对面齐射都飞在半空了，你还一动不动笔直往前开啊。",
      en: "Shells were in the air for ten seconds and you never touched the rudder.",
    },
    {
      zh: "这波走直线吃满一整排雷，偶尔变个速打个舵能省一半血。",
      en: "Ate a full torp spread sailing straight—WASD hacks save lives.",
    },
    {
      zh: "加速减速键不是装饰品，公海亮着就得多晃几下骗散布。",
      en: "Your throttle and rudder aren't decorative—mix up speed and course when spotted.",
    },
    {
      zh: "{ship}在公海笔直狂奔，对面大船闭着眼都能算准你的位置。",
      en: "{ship} ran in a ruler-straight line—easy math for every red gunner.",
    },
    {
      zh: "全程四档直走像在逛公园，公海巡洋得时刻保持蛇皮走位。",
      en: "Full ahead like a Sunday cruise—open-water cruisers live on jukes.",
    },
    {
      zh: "对面驱逐就喜欢你这种不变速不转弯的耿直走位，雷全白送。",
      en: "Red DDs love straight-line cruisers—throw in a random turn every 20 seconds.",
    },
    {
      zh: "开镜瞄准一爽就忘了看船，直线开了十秒直接被跨射带走。",
      en: "Got glued to sniper view and sailed straight into a nasty salvo.",
    },
    {
      zh: "来袭预警都亮了还不打舵，是在考验对面炮术吗。",
      en: "Incoming fire alert popped and you kept sailing straight—bold strategy.",
    },
    {
      zh: "直线拖刀等于帮对面算好提前量，扭起来才能把火力吸走。",
      en: "Kiting in a straight line still gets you chunked—weave while you run.",
    },
    {
      zh: "{ship}这走位太老实了，公海亮灯时记得左右摇摆加减速。",
      en: "Way too predictable in {ship}—juke and throttle-play whenever you're lit.",
    },
    {
      zh: "明明手握机动优势却硬扛齐射，下次多用转舵把炮弹甩开。",
      en: "You had the rudder shift to dodge that—use your agility instead of eating hits.",
    },
    {
      zh: "进点走直线、撤退也走直线，这波雷吃得一点都不冤。",
      en: "Straight in, straight out—those torpedoes basically had your name on them.",
    },
    {
      zh: "被亮了还保持匀速前行，对面狙击手直接给你发感谢信。",
      en: "Holding steady speed while spotted is every red sniper's favorite gift.",
    },
    {
      zh: "开炮的时候也别忘了手搓WASD，站桩输出太容易被集火了。",
      en: "Don't forget WASD while shooting—stationary cruisers melt fast.",
    },
    {
      zh: "这波吃雷纯属巡航模式忘了关，看到烟雾先变个向准没错。",
      en: "Forgot to turn off autopilot near enemy smoke—change course before torps arrive.",
    },
    {
      zh: "{ship}机动性摆在那呢，别老直线硬吃伤害，扭一扭海阔天空。",
      en: "{ship} can actually turn—use that rudder and watch red salvos splash wide.",
    },
    {
      zh: "全程匀速直线运动，物理老师看了都夸你标准，战绩可不夸。",
      en: "Constant velocity in a straight line—great for physics class, rough for WR.",
    },

    // Wasting radar / bad utility timing
    {
      zh: "这波雷达开空气了，按之前先看看小地图确定人在不在圈里。",
      en: "Popped radar on empty water—check the minimap before burning that charge.",
    },
    {
      zh: "{ship}雷达交得太急，队友炮口还没转过来时间就结束了。",
      en: "{ship} hit radar too early—it wore off before your team could even shoot.",
    },
    {
      zh: "空雷达亮了个寂寞，下次等点位开始掉进度再按更稳妥。",
      en: "Wasted a radar charge on thin air—wait until the cap ticks or smoke blooms.",
    },
    {
      zh: "手里捏着水听结果硬吃三颗雷，消耗品留着下局用可不继承。",
      en: "Ate three torps with hydro still off cooldown—you can't take it to the next match.",
    },
    {
      zh: "雷达刚交完对面驱逐才进点拉烟，这时间差卡得真难受。",
      en: "Burned radar ten seconds before the red DD smoked the cap—painful timing.",
    },
    {
      zh: "{ship}带着雷达结果全场没亮到几秒小船，功能性有点浪费。",
      en: "{ship} brought radar to the party and barely got any DD spotting out of it.",
    },
    {
      zh: "队友都在山后面打不到，这时候开雷达纯属给对面报个信。",
      en: "No point popping radar when your team has no firing lines—sync up first.",
    },
    {
      zh: "刚开局离点还有十几公里就把雷达按了，手滑得有点离谱。",
      en: "Fat-fingered radar miles away from the cap—expensive misclick.",
    },
    {
      zh: "明明有水听防身却不开，盲冲烟雾被贴脸雷翻实在太亏。",
      en: "Pushed blind into smoke without popping hydro—asking for point-blank torps.",
    },
    {
      zh: "驱逐就在烟里洗你，雷达怎么憋到回港都没舍得按呢。",
      en: "Red DD farmed you from smoke while your radar stayed untouched all game.",
    },
    {
      zh: "{ship}这波假雷达白费了，留给抢点拉锯战能直接定胜负。",
      en: "Threw away a precious {ship} radar—save it for when the cap actually matters.",
    },
    {
      zh: "水听开太早导致真来雷的时候正好进CD，节奏没踩对。",
      en: "Popped hydro way too early and had it on cooldown when the torps actually came.",
    },
    {
      zh: "雷达一按自己先灭不了点，结果小船没打死反倒把自己搭进去了。",
      en: "Popped radar from an exposed spot and traded your whole ship for a brief spot.",
    },
    {
      zh: "跟队友雷达撞车叠一起开了，下次稍微错开点能照双倍时间。",
      en: "Stacked radar right on top of a teammate's—stagger them for double coverage.",
    },
    {
      zh: "防空弹幕和雷达都捏得死死的，沉了才发现消耗品还是满的。",
      en: "Sank with full consumables still sitting in the tray—use 'em or lose 'em.",
    },
    {
      zh: "{ship}雷达覆盖不到点圈还硬开，往前多挪两公里效果翻倍。",
      en: "Popped {ship} radar out of range of the cap—scoot two clicks closer first.",
    },
    {
      zh: "对面小船早跑出雷达圈了才按，下次看准最后亮灯位置再交。",
      en: "Triggered radar after the DD already left range—watch their last-known marker.",
    },
    {
      zh: "水听没开就敢往雷区里钻，这波吃雷完全可以避免的。",
      en: "Cruised straight into a torp corridor with hydro off—totally avoidable.",
    },
    {
      zh: "雷达交得毫无威胁，对面驱逐根本不怕你这一波。",
      en: "Low-impact radar timing—the enemy DD barely had to break a sweat.",
    },
    {
      zh: "好钢要用在刀刃上，雷达别一亮灯就条件反射地乱按。",
      en: "Don't panic-hit radar the instant you get spotted—save it for a real kill window.",
    },

    // Overextending & getting focus-fired
    {
      zh: "冲得比驱逐还靠前，对面五艘船瞬间把你当头号靶子。",
      en: "Pushed ahead of your own DDs and instantly became red team's favorite piñata.",
    },
    {
      zh: "{ship}这波压太深了，一亮灯头上跳出个5直接心态爆炸。",
      en: "{ship} overextended hard—seeing '5' on Priority Target is never a good sign.",
    },
    {
      zh: "开局三分钟就单枪匹马冲点，巡洋可不是拿来当敢死队的。",
      en: "Solo-charged the cap at minute three—cruisers aren't built for YOLO duty.",
    },
    {
      zh: "队友都还没跟上来你就先顶脸上去了，集火融化也就几秒的事。",
      en: "Outran your whole support line and got focus-fired into oblivion.",
    },
    {
      zh: "追着残血一头扎进敌方大部队，人头没拿到反倒白给一条命。",
      en: "Chased a low-HP ship straight into the red fleet—classic tunnel vision.",
    },
    {
      zh: "{ship}冲锋陷阵的精神可嘉，但下次等战列大哥先抗几轮再上。",
      en: "Love the bravery in {ship}, but let your BBs tank the opening salvos next time.",
    },
    {
      zh: "没算好撤退路线就一头扎进点里，进了圈才发现根本退不出来。",
      en: "Drove into the cap with no exit plan and got pinned down to sink.",
    },
    {
      zh: "这波强行前压属于硬送节奏，巡洋活着拖到后期比啥都值钱。",
      en: "That early push threw away your impact—late-game cruisers carry matches.",
    },
    {
      zh: "对面一整条线全在等你冒头，你偏偏第一个冲出去吃满伤害。",
      en: "The whole red flank was pre-aimed and you volunteered to tank it first.",
    },
    {
      zh: "明明是优势局却太上头前冲，差点把好局势白白浪没了。",
      en: "Got way too aggressive while ahead—no need to throw HP when you're winning.",
    },
    {
      zh: "{ship}往敌方火力网中心一扎，连损管带维修都救不回来。",
      en: "{ship} dove straight into a crossfire that no heal on earth could save.",
    },
    {
      zh: "冲得太猛跟大部队脱节，想拉防空想支援谁都够不着。",
      en: "Overextended way past your team—too far ahead to help or get helped.",
    },
    {
      zh: "这波单车独闯龙潭太莽了，巡洋讲究的是拉扯不是硬换。",
      en: "Solo-charging five ships is rough—cruisers win by kiting, not trading faces.",
    },
    {
      zh: "一看对面退了就猛踩油门追，结果一脚踩进人家埋伏圈。",
      en: "Hit full throttle chasing a kite and walked right into their trap.",
    },
    {
      zh: "前五分钟掉血比战列还快，下次开局稍微稳一点别急着亮。",
      en: "Bled HP faster than a battleship in the first five minutes—ease into the flank.",
    },
    {
      zh: "{ship}太早暴露在交叉火力下，血条像坐滑梯一样往下掉。",
      en: "{ship} wandered into a nasty crossfire and watched the health bar evaporate.",
    },
    {
      zh: "硬顶着两艘战列强行压线，这波操作勇猛有余稳健不足。",
      en: "Bowing straight into two BBs is heroic, sure, but kiting keeps you in the fight.",
    },
    {
      zh: "残血还往前冲想换一个，其实灭点撤走拉扯能多打三倍伤害。",
      en: "Yolo'd on low HP for one kill when going dark would've tripled your output.",
    },
    {
      zh: "推进前先看队友阵型，一个人突前除了当集火靶子没别的效果。",
      en: "Check if your team is actually pushing with you before committing forward.",
    },
    {
      zh: "这波冲山冲过头直接露在对面脸上了，刹车记得早点踩。",
      en: "Overshot your island cover right into red team's lap—hit the brakes sooner.",
    },
    {
      zh: "巡洋开局先试探再决定压不压，无脑往前冲很容易瞬间下班。",
      en: "Feel out the flank first—blindly charging early is the fastest way back to port.",
    },
    {
      zh: "{ship}这把像开成了驱逐舰一样往前顶，可惜没人家那隐蔽。",
      en: "Drove {ship} like a destroyer without having destroyer concealment.",
    },
    {
      zh: "被四个人同时集火还不肯停火灭点，硬刚到底确实吃不消。",
      en: "Four ships locked on and you kept shooting—stop firing and go dark to reset.",
    },
    {
      zh: "压线压到对面家里去了，队友支援根本赶不上这波节奏。",
      en: "Pushed so deep into red territory your team couldn't even reach you in time.",
    },

    // Out of position, hiding behind useless islands, lack of support
    {
      zh: "选的这座山把你跟战场彻底隔绝了，全程打山打得挺开心。",
      en: "That island blocked your own guns more than red team's—check your firing arcs.",
    },
    {
      zh: "{ship}猫在后排山后看戏半天，点位丢了你才慢慢开出来。",
      en: "{ship} camped behind a backline rock until the cap was already gone.",
    },
    {
      zh: "卡山卡成孤岛了，对面早就转场你还在原地等空气。",
      en: "Still parked behind that island long after the whole red flank rotated away.",
    },
    {
      zh: "这位置离点位太远了，自家驱逐在前面挨揍根本指望不上你。",
      en: "Parked way too far back—your friendly DD got jumped with zero cruiser backup.",
    },
    {
      zh: "全程躲在战列屁股后面摸鱼，巡洋的支援作用基本没发挥出来。",
      en: "Hiding behind your own BBs all match leaves the flank starving for support.",
    },
    {
      zh: "{ship}这走位有点脱节，既没控到点也没架出像样的火力。",
      en: "{ship} got caught out of position—too far to contest caps or hold a crossfire.",
    },
    {
      zh: "在地图边角绕了一大圈，等赶到正面队友都快打完收工了。",
      en: "Took the scenic route around the map border and missed the actual fight.",
    },
    {
      zh: "自家驱逐进点抢旗你在十公里外看风景，下次靠前一点罩着他。",
      en: "Your DD fought for the cap while you sightseeing-cruised ten clicks back.",
    },
    {
      zh: "这座山太高了，一轮齐射全砸山坡上，赶紧换个有射界的位置。",
      en: "Your shells kept kissing the cliff—reposition when a mountain eats your salvos.",
    },
    {
      zh: "一直守在没人来的空路，小地图一瞟早该转场支援中路了。",
      en: "Guarded an empty flank for five minutes—read the minimap and flex mid sooner.",
    },
    {
      zh: "{ship}站位太保守，对面驱逐在点里跳广场舞你都够不着。",
      en: "{ship} played so passively red DDs danced freely inside the cap all match.",
    },
    {
      zh: "光顾着躲炮却把阵地全让了，保血是为了打输出不是为了散步。",
      en: "Saved HP by giving up the whole flank—stay safe, but keep your guns working.",
    },
    {
      zh: "停船卡山卡死了退路，对面一压上来直接被包饺子。",
      en: "Wedged yourself nose-in with no escape route and got cornered when they pushed.",
    },
    {
      zh: "对面航母把队友炸得嗷嗷叫，你的防空圈却在另一头孤零零挂机。",
      en: "Red CV farmed your teammates while your AA sat lonely on the other side.",
    },
    {
      zh: "打完一条线就站在原地发呆，其实顺势切中路能收割一大波。",
      en: "Stalled out after winning your flank—push into mid to snowball the advantage.",
    },
    {
      zh: "{ship}这场存在感偏低，找个能覆盖点位又能输出的好位置很重要。",
      en: "Quiet match for {ship}—find a spot that covers the cap and keeps the guns hot.",
    },
    {
      zh: "卡在山缝里进退两难，一艘驱逐过来就把你逼得动弹不得。",
      en: "Got trapped in a narrow island channel where one DD could lock you down.",
    },
    {
      zh: "为了躲一艘战列跑去地图底线，结果全场少了一门关键火力。",
      en: "Retreated all the way to the A-line from one BB and took yourself out of the game.",
    },
    {
      zh: "全程只盯着对面战列刷伤害，点里亮着的小船看都不看一眼。",
      en: "Farmed BBs nonstop while ignoring the spotted enemy DD sitting in the cap.",
    },
    {
      zh: "对面早跑出射界了你还在烟里干蹲着，赶紧动起来跟节奏吧。",
      en: "Camped in smoke long after your targets moved out of line of sight.",
    },
    {
      zh: "{ship}这把转场慢了半拍，每次刚架好炮对面就已经撤出射程。",
      en: "{ship} rotated a step too late—red team kept slipping out of range before you set up.",
    },
    {
      zh: "明明是防空好手却单飞远离主力，让队友白白挨了好多波空袭。",
      en: "Wandered off solo instead of overlapping AA with your team against the red CV.",
    },
    {
      zh: "走位太靠边线导致射界受限，往内线收一点就能照顾两条路。",
      en: "Hugged the map edge too hard—playing closer to center lets you cover two flanks.",
    },
    {
      zh: "只管自己卡山安心洗船，没注意侧翼早崩了，转头就被抄后路。",
      en: "Got cozy behind cover and missed your flank collapsing until they flanked you.",
    },
    {
      zh: "这把对线节奏有点乱，先稳住站位再找机会输出会舒服很多。",
      en: "Positioning got messy—anchor on a solid lane first, then let the DPM flow.",
    },
    {
      zh: "{ship}离主力太远导致孤立无援，巡洋抱团打交叉才最香。",
      en: "{ship} drifted too far from the fleet—cruisers shine brightest with team crossfires.",
    },
    {
      zh: "一直在最大射程外摸奖，命中率低还帮不上前排的忙。",
      en: "Lobbing shells from max range barely scratches them—move up a notch to help the front.",
    },
    {
      zh: "卡山时忘了留倒车空间，一被亮想缩回去结果直接卡礁石上了。",
      en: "Ran aground trying to back into cover—always leave yourself room to reverse.",
    },
  ],
};
