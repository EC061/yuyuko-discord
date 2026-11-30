import type { Line, Tone } from "./types";

export const SHIP_SUBMARINE: Record<Tone, Line[]> = {
  positive: [
    // Sonar pings, double pings, homing torps, DCP baiting
    {
      zh: "双Ping锁得死死的，制导雷拐着弯追进对面怀里。",
      en: "Those double pings locked on tight and curved the homing torps right home.",
    },
    {
      zh: "{ship}这声纳准头绝了，对面损管刚交完二连Ping就续上了。",
      en: "Clean sonar work in {ship} — baited their DCP and re-pinged the second it dropped.",
    },
    {
      zh: "白Ping骗损管、双Ping收人头，这节奏拿捏得像教科书。",
      en: "Single ping to burn DCP, double ping to seal the deal — textbook sub tempo.",
    },
    {
      zh: "声导雷一路紧咬船尾不放，对面大船扭到怀疑人生。",
      en: "Those acoustic torps chased red BBs like heat-seekers until they ran out of rudder.",
    },
    {
      zh: "脉冲打得又刁又稳，山后拐弯雷都能精准锁头。",
      en: "Sharp pings all match — even your island-curving homing salvos found their mark.",
    },
    {
      zh: "先放雷再补声纳，对面根本来不及反应就吃满一套。",
      en: "Launching first and pinging late gave the red team zero time to dodge.",
    },
    {
      zh: "{ship}的声纳像开了自瞄，对面走位再骚也照样挂标。",
      en: "{ship} landed sonar pings like an aimbot — no amount of juking saved them.",
    },
    {
      zh: "卡着对面损管CD补第二发脉冲，进水叠得对面直呼救命。",
      en: "Timing the follow-up ping right after their DCP expired stacked nasty floods.",
    },
    {
      zh: "制导雷和直雷混着放，打得对面猜不透你的套路。",
      en: "Mixing homing torps with dumb-fire spreads kept the red flank guessing all game.",
    },
    {
      zh: "尾雷临走还顺手送份大礼，追着{ship}跑的船血亏。",
      en: "Those stern-tube parting gifts punished anyone brave enough to chase {ship}.",
    },
    {
      zh: "一声脉冲下去对面全员紧绷，光靠标点就把阵型打散了。",
      en: "One ping sent half their flank scrambling — pure psychological warfare.",
    },
    {
      zh: "双标一亮对面直接交损管，你顺手再挂一标血赚。",
      en: "Forced an instant DCP with the double ping and still had another waiting.",
    },
    {
      zh: "声纳不乱按，出手必命中，这才是高端潜艇的耐心。",
      en: "Zero wasted pings — waiting for clean shots paid off in real damage.",
    },
    {
      zh: "那几波贴脸直雷稳准狠，连声纳都省得暴露位置。",
      en: "Cold-blooded unguided salvos up close without even giving away a ping.",
    },
    {
      zh: "{ship}这波声导连击太丝滑，对面战列扭断舵也躲不开。",
      en: "Silky homing combos from {ship} — enemy battleships never stood a chance.",
    },
    {
      zh: "延迟锁头这手太老练，鱼雷快贴脸才亮双Ping。",
      en: "Delaying the ping until the torps were nearly there was straight-up big brain.",
    },
    {
      zh: "对面大船刚修完火就被你挂上双标，心态直接裂开。",
      en: "Pinging a BB right after they DCP'd a fire is peak submarine menace.",
    },
    {
      zh: "每一轮雷都踩在对方转向点上，预判拉满。",
      en: "Every torpedo salvo caught them mid-turn — top-tier lead and timing.",
    },
    {
      zh: "这局声导雷命中率离谱，对面海面全是你的追踪鱼。",
      en: "Wild homing accuracy today — the red team could not shake your torps.",
    },
    {
      zh: "脉冲打完立刻静音溜走，鱼雷自己就把活干完了。",
      en: "Pinged, vanished, and let the acoustic fish finish the job on their own.",
    },
    {
      zh: "双Ping锁船头破防太痛了，对面大船硬生生被咬掉半血。",
      en: "Double-pinged right on the bow — chunked down heavy targets with ease.",
    },
    {
      zh: "不贪无脑连Ping，看准损管空窗才下重手，老江湖了。",
      en: "Held your pings for the DCP window instead of spamming — veteran discipline.",
    },
    {
      zh: "{ship}的鱼雷像长了眼睛，对面怎么减速变速都能咬上。",
      en: "Torps from {ship} tracked through every throttle juke like they had eyes.",
    },
    {
      zh: "近距离盲放直雷一发入魂，连反潜机都没机会起飞。",
      en: "Point-blank dumb-fire ambush landed before their ASW planes even launched.",
    },
    {
      zh: "一轮声导逼转舵、二轮直雷封退路，这配合自己跟自己打。",
      en: "Homing torps forced the turn and unguided torps sealed the exit — nasty setup.",
    },

    // Diving to dodge, ASW evasion, slippery survival
    {
      zh: "满天反潜机红圈愣是没蹭掉你一片漆，水下泥鳅名不虚传。",
      en: "Dodged a whole sky full of ASW drops without a scratch — slippery as an eel.",
    },
    {
      zh: "放完声纳秒变向加下潜，对面航空深弹全砸空气上了。",
      en: "Changed course and dove right after pinging, leaving red ASW bombing empty ocean.",
    },
    {
      zh: "{ship}躲红圈跟跳舞似的，对面反潜机白飞了一整局。",
      en: "{ship} danced through every red circle — enemy ASW planes worked overtime for nothing.",
    },
    {
      zh: "水下深度切得贼溜，卡着深弹落点擦边溜走。",
      en: "Crisp depth changes let you slip right past the depth charge splash zones.",
    },
    {
      zh: "对面三家一起呼叫空袭都没炸出油花，这走位太滑了。",
      en: "Three ships dropped airstrikes on you and still drew zero oil — absurd evasion.",
    },
    {
      zh: "发完脉冲反手倒车变深，对面预判红圈全扑了个空。",
      en: "Reversing and diving after a ping broke every single enemy ASW lead.",
    },
    {
      zh: "海面深水炸弹炸成喷泉，你在60米深处喝茶看戏。",
      en: "Depth charges turned the surface into geysers while you cruised calmly at max depth.",
    },
    {
      zh: "被亮瞬间秒潜断视野，对面集火全打在了水花上。",
      en: "Dropped below periscope depth the instant you got spotted — clean escape.",
    },
    {
      zh: "连躲好几轮骑脸反潜还能全身而退，求生欲和手法都在线。",
      en: "Juked multiple point-blank depth charge runs and walked away clean.",
    },
    {
      zh: "不走直线不贪输出，对面连你一片油迹都没打出来。",
      en: "Never sailed straight after a ping and kept your hull completely leak-free.",
    },
    {
      zh: "{ship}简直像涂了润滑油，反潜红圈怎么铺都框不住你。",
      en: "{ship} was greased lightning underwater — no ASW carpet could pin you down.",
    },
    {
      zh: "敌方驱逐冲上来丢深弹，你反向绕圈直接给它遛晕了。",
      en: "An enemy DD rushed in to depth-charge you and got ankles broken underwater.",
    },
    {
      zh: "每次声纳暴露后都果断换位，对面空袭永远慢你半拍。",
      en: "Relocating after every sonar burst kept enemy airstrikes permanently one step behind.",
    },
    {
      zh: "踩着红圈边缘丝血变速躲开，这水下微操真稳。",
      en: "Throttle-juking right along the edge of red circles — icy underwater micro.",
    },
    {
      zh: "被对潜监控扫到也不慌，极限走位硬生生扛过空袭潮。",
      en: "Even enemy sub surveillance couldn't sink you — survived the whole ASW storm.",
    },
    {
      zh: "深潜躲雷达、上浮换呼吸，节奏卡得对面毫无办法。",
      en: "Diving under radar and popping up out of range left red cruisers helpless.",
    },
    {
      zh: "对面深弹全砸在你十秒前的位置，预判博弈你完胜。",
      en: "Every depth charge hit where you were ten seconds ago — you won the mind game.",
    },
    {
      zh: "水下蛇皮走位拉满，愣是把对面的反潜CD全骗空了。",
      en: "S-turning underwater baited out their entire flank's ASW cooldowns for free.",
    },
    {
      zh: "顶着满屏反潜警告冷静变深，半点不乱阵脚。",
      en: "Stayed cool under nonstop ASW alerts and slid safely out of the drop zone.",
    },
    {
      zh: "{ship}这波紧急下潜太及时，差点就被集火结果毫发无损。",
      en: "Clutch crash dive in {ship} — dodged a whole salvo and slipped away untouched.",
    },
    {
      zh: "贴着山体卡视角躲空袭，这地形利用简直老六天花板。",
      en: "Hugging island cover to throw off airstrike angles was sneaky in the best way.",
    },
    {
      zh: "敌方战列疯狂盲砸红圈，全给你当免费烟花看了。",
      en: "Red BBs spammed blind ASW drops and gave you a free fireworks show.",
    },

    // Battery / dive capacity management
    {
      zh: "控电控得跟精密仪器似的，关键时刻永远留着满格氧气。",
      en: "Managed dive capacity like a Swiss watch — always had battery when it mattered.",
    },
    {
      zh: "安全区悄悄上浮回电，进战区永远电量充沛，细节拉满。",
      en: "Recharging safely behind cover meant you entered every fight with a full battery.",
    },
    {
      zh: "{ship}这电量管理太稳了，全程没给对面抓过一次亏电上浮。",
      en: "Rock-solid battery discipline in {ship} — never once forced to surface in trouble.",
    },
    {
      zh: "该浮水面赶路就浮水面，一点多余的电量都不瞎耗。",
      en: "Cruised surfaced in safe water and saved every second of dive capacity for combat.",
    },
    {
      zh: "电量条从没见过红，潜得下去也撤得出来，老练。",
      en: "Never let the dive timer hit red — always kept enough juice to disengage.",
    },
    {
      zh: "卡着山影浮起来换气回电，对面压根不知道你在哪充电。",
      en: "Tucked behind islands to top off battery completely unseen — clean routing.",
    },
    {
      zh: "没把电量浪费在赶路上，打团时想潜多久就潜多久。",
      en: "Didn't burn oxygen on rotations, so you had endless dive time during the brawl.",
    },
    {
      zh: "留足撤退电才敢前压，这风险控制比好多老玩家还稳。",
      en: "Always banked reserve battery before pushing in — smart risk management.",
    },
    {
      zh: "水面潜行靠隐蔽省电，真正遇险时电量管够。",
      en: "Used surface stealth to conserve battery until diving was actually needed.",
    },
    {
      zh: "{ship}这局换气时机找得真刁，每次上浮都在视野死角。",
      en: "Every surface recharge in {ship} happened cleanly inside the enemy's blind spot.",
    },
    {
      zh: "关键残局还捏着大半管电，直接把对面耗到绝望。",
      en: "Heading into late game with over half a battery let you outlast everyone.",
    },
    {
      zh: "潜望镜和水面切换丝滑，省出来的电量全换成了输出机会。",
      en: "Smooth toggling between surface and periscope turned saved battery into free strikes.",
    },
    {
      zh: "从头到尾没出现过强行上浮的尴尬，控电基本功扎实。",
      en: "Zero panic surfaces all battle — textbook dive capacity fundamentals.",
    },
    {
      zh: "打完一波立刻拉出隐蔽圈回电，循环节奏丝般顺滑。",
      en: "Dropped stealth, recharged, and went right back to hunting — effortless cycle.",
    },
    {
      zh: "知道什么时候该憋气、什么时候该撤，电量账算得门清。",
      en: "Knew exactly when to stay submerged and when to bail out for air.",
    },
    {
      zh: "残血靠最后一点电量溜出敌阵，这波精打细算救了自己一命。",
      en: "Escaped on fumes of dive capacity — squeezed value out of every last second.",
    },
    {
      zh: "全队都在拼消耗的时候，你电量满格从容接管战局。",
      en: "While everyone else ran dry, your full battery let you take over the endgame.",
    },
    {
      zh: "用隐蔽换电量、用电量换生存，这潜艇理解很透彻。",
      en: "Trading stealth for battery and battery for survival — sharp submarine game sense.",
    },

    // Spotting, periscope recon, sub surveillance
    {
      zh: "潜望镜悄咪咪点亮一整条线，队友在后面爽抽得合不拢嘴。",
      en: "Quiet periscope spotting lit up the whole flank so your team could farm for free.",
    },
    {
      zh: "{ship}这视野给得太舒服了，对面大船全程裸奔挨揍。",
      en: "{ship} kept enemy capital ships perma-lit — your team feasted on that vision.",
    },
    {
      zh: "一发对潜监控直接抓出对面老六，队友反潜机瞬间集火收掉。",
      en: "Clutch sub surveillance caught the red sub red-handed for an instant team airstrike.",
    },
    {
      zh: "不急着按声纳暴露自己，先稳稳替队友保视野，团队意识满分。",
      en: "Held your pings to keep spotting undisturbed — unselfish team play.",
    },
    {
      zh: "水听器一开摸清对面走位，提前给队友标好雷区和脆皮。",
      en: "Great hydrophone reads mapped out their flank before they even showed up.",
    },
    {
      zh: "对面潜艇刚想偷袭就被你反手亮出来，水下反侦察一把好手。",
      en: "Shut down the enemy sub with timely surveillance — owned the underwater duel.",
    },
    {
      zh: "卡在潜望镜深度稳稳当移动眼位，对面烟散就得挨打。",
      en: "Parked at periscope depth as an invisible ward, keeping red cruisers honest.",
    },
    {
      zh: "这局不仅能咬人还能点灯，比好多驱逐的视野贡献都高。",
      en: "Spotted like a veteran DD while still threatening torps from below.",
    },
    {
      zh: "死死盯住对面关键脆皮不放光，队友跨图集火不要太轻松。",
      en: "Kept priority targets lit nonstop so your team could crossfire them down.",
    },
    {
      zh: "{ship}简直是海面幽灵哨兵，对面刚露头就被队友齐射招待。",
      en: "{ship} played like a ghost scout — the moment reds poked out, they got punished.",
    },
    {
      zh: "卡着对面隐蔽圈边沿点灯，既不亮自己又让敌人无处藏身。",
      en: "Skirted right outside detection range to spot without ever risking your hull.",
    },
    {
      zh: "对潜监控开得恰到好处，直接断了敌方潜艇绕后偷家的念想。",
      en: "Spot-on sub surveillance snuffed out the enemy sub's flanking play.",
    },
    {
      zh: "水下视野拉满，把对面巡洋舰卡山的位置照得明明白白。",
      en: "Lit up island-hugging cruisers so your battleships could overmatch them.",
    },
    {
      zh: "宁可少放一轮雷也要保住关键视野，这波大局观太顶了。",
      en: "Prioritized keeping the flank spotted over greedy torp runs — high-IQ macro.",
    },
    {
      zh: "悄悄绕到侧翼把对面后排点成圣诞树，队友输出直接起飞。",
      en: "Flanked around and lit up their backline like a Christmas tree for your team.",
    },
    {
      zh: "对面驱逐想拉烟偷点，结果被你贴边点亮根本藏不住。",
      en: "Kept pressure on enemy DDs trying to sneak around — nowhere to hide.",
    },
    {
      zh: "你往那条线一蹲，对面整条战线全在裸奔状态。",
      en: "Just by holding periscope depth there, you stripped the whole enemy flank of stealth.",
    },
    {
      zh: "反潜监控加团队集火，对面小黑鱼连还手的机会都没有。",
      en: "Popped sub surveillance at the perfect moment and deleted the opposing sub.",
    },
    {
      zh: "用潜望镜死锁敌方推进路线，队友提前架好炮轻松收割。",
      en: "Spotted their push early so your team could set up an easy crossfire.",
    },
    {
      zh: "这局视野压制太狠了，对面根本不敢往前多迈一步。",
      en: "Your vision control froze their push cold — nobody dared move forward.",
    },

    // Contesting caps, area denial, map control
    {
      zh: "潜望镜深度硬生生卡住点位，对面占点条卡死半天动不了。",
      en: "Held the cap contested from periscope depth and stalled their points completely.",
    },
    {
      zh: "{ship}顶着压力偷下关键点，直接帮全队盘活了比分。",
      en: "{ship} sneaked a clutch cap under pressure and swung the whole points race.",
    },
    {
      zh: "在敌方眼皮底下悄悄拿点，对面发现时点已经变蓝了。",
      en: "Stole the cap right under their noses — by the time they noticed, it was yours.",
    },
    {
      zh: "光凭一条潜艇就封死了整条战线的推进，威慑力拉满。",
      en: "Locked down an entire flank solo just with the threat of your torps.",
    },
    {
      zh: "进点断占一气呵成，对面驱逐气得满点位乱转找不到人。",
      en: "Contested the cap cleanly and left the enemy DD spinning in circles looking for you.",
    },
    {
      zh: "占点、断点两手抓，完全不像那些只会拉边摸鱼的潜艇。",
      en: "Actually played the objectives instead of touring the map border — huge impact.",
    },
    {
      zh: "对面大船看到点里变黄直接调头跑路，你这存在感太吓人了。",
      en: "The cap turned contested and red BBs immediately slammed reverse — pure zoning power.",
    },
    {
      zh: "关键时刻潜进点里续住比分，给队友争取了宝贵的翻盘时间。",
      en: "Slipped into the cap to freeze enemy ticks and buy your team time to turn it around.",
    },
    {
      zh: "卡在点边既能断占又能随时撤退，进退自如。",
      en: "Played the cap edge smartly — contested safely with an easy exit lined up.",
    },
    {
      zh: "{ship}把那片海域变成了禁区，对面谁敢进点谁就挨雷。",
      en: "{ship} turned that cap into a no-go zone — anyone entering ate torps.",
    },
    {
      zh: "绕后偷掉对面家里的点，直接逼得敌方主力回防乱了阵脚。",
      en: "Back-capped their home zone and pulled half the red team out of position.",
    },
    {
      zh: "前期稳占点、中期卡通道，每一步都踩在赢游戏的点子上。",
      en: "Grabbed early caps and choked off mid-game lanes — pure win-condition play.",
    },
    {
      zh: "残局大胆进点拿分，没有躲在角落干看，这份担当赞一个。",
      en: "Stepped up to cap in the clutch instead of hiding in a corner — respect.",
    },
    {
      zh: "对面明明人多却不敢进点，全被你水下威慑给唬住了。",
      en: "Outnumbered on the flank yet still kept reds out of the cap through sheer threat.",
    },
    {
      zh: "一边断占一边放声纳骚扰，对面整条线的节奏全被你搅黄了。",
      en: "Stalled the cap while harassing with pings — completely wrecked their flank tempo.",
    },
    {
      zh: "精准判断敌方雷达空窗进点占领，这波胆大心细。",
      en: "Read the radar cooldown and took the cap right in the safe window — slick move.",
    },
    {
      zh: "把通道封得水泄不通，对面想转场支援都得先问你同不同意。",
      en: "Locked down the choke point so red reinforcements had to take the long way around.",
    },
    {
      zh: "点位控制力拉满，敌方分数卡在半路眼睁睁看着被反超。",
      en: "Your cap pressure starved their points ticking while your team pulled ahead.",
    },

    // General submarine mastery, ambushes, flanking, stealth
    {
      zh: "{ship}这把真正玩出了深海幽灵的味道，来无影去无踪。",
      en: "{ship} played like a true deep-sea ghost — struck hard and vanished into the blue.",
    },
    {
      zh: "绕后摸进敌方后排搞事情，对面大船全程提心吊胆。",
      en: "Slipped behind enemy lines and made their backline sweat all match.",
    },
    {
      zh: "隐蔽保持得像开了挂，整局下来对面几乎没见过你几面。",
      en: "Practically stayed dark all battle — the red team barely saw your conning tower.",
    },
    {
      zh: "这波水下伏击太地道了，挑落单大船狠狠地咬了一口。",
      en: "Textbook underwater ambush — isolated a lonely BB and tore it apart.",
    },
    {
      zh: "进场时机挑得真毒，等对面反潜船走远才出手收割。",
      en: "Waited for the enemy escorts to rotate away before striking — lethal patience.",
    },
    {
      zh: "拉边绕侧但不脱节，关键团战总能从意想不到的角度冒出来。",
      en: "Flanked wide without leaving the fight — always popped up from the nastiest angle.",
    },
    {
      zh: "{ship}这一局把水下老六艺术发挥到了极致，对面公屏怕是要破防。",
      en: "Peak underwater gremlin energy in {ship} — red team chat is definitely salty.",
    },
    {
      zh: "不贪人头不送命，打完一套就撤，标准的高手潜艇打法。",
      en: "Hit hard, faded out, never got greedy — certified unicum sub discipline.",
    },
    {
      zh: "残局水下隐身施压，逼得对面走位变形直接送给队友吃。",
      en: "Late-game stealth pressure forced enemy ships broadside straight into your team.",
    },
    {
      zh: "前后鱼雷管轮番招待，对面想贴你脸反倒自己先沉了。",
      en: "Rotated bow and stern tubes so well that rushers sank before reaching you.",
    },
    {
      zh: "把潜艇的机动和隐蔽用活了，转线支援快得像艘隐形驱逐。",
      en: "Rotated flanks fast and stayed dark — played like an invisible destroyer.",
    },
    {
      zh: "专挑对面推进领头羊下手，一轮雷就把敌方冲锋打哑火了。",
      en: "Focused down their lead pusher and stopped the red charge dead in its tracks.",
    },
    {
      zh: "{ship}这把存在感拉满，水下闷声发大财把对面折磨够呛。",
      en: "{ship} quietly ran the lobby from beneath the waves and drove the reds crazy.",
    },
    {
      zh: "该怂时绝不硬刚，该咬人时绝不手软，潜艇节奏稳如老狗。",
      en: "Knew when to stay quiet and when to strike — rock-steady submarine pacing.",
    },
    {
      zh: "对面防了一整局还是着了你的道，这波心理博弈满分。",
      en: "They braced for you all match and still walked right into your trap.",
    },
    {
      zh: "这才是能帮队友赢比赛的潜艇，视野、占点、威慑全在线。",
      en: "This is how you carry in a sub — vision, caps, and lethal torp threat all clicking.",
    },
    {
      zh: "隐蔽拉满、输出到位、走位风骚，把{ship}开成了深海噩梦。",
      en: "Stealthy, lethal, and impossible to pin down — turned {ship} into a nightmare below.",
    },
  ],

  negative: [
    // Getting depth-charged, ASW-bombed, oil slicks, not moving after pinging
    {
      zh: "发完声纳还走大直线，对面反潜机闭着眼都能把红圈糊你脸上。",
      en: "Sailing straight after pinging made it an easy tap-in for red ASW planes.",
    },
    {
      zh: "{ship}这局快成反潜机标靶了，按完声纳记得立刻变向加变速。",
      en: "{ship} turned into an ASW magnet — change course and speed right after pinging.",
    },
    {
      zh: "满海面都是你漏出来的油花，对面顺着油迹就能追着炸鱼。",
      en: "Leaving an oil slick gave red airstrikes a GPS trail — juke those first drops.",
    },
    {
      zh: "红圈刚落你正好一头扎进去，这波是主动帮对面刷反潜命中啊。",
      en: "Steered right into the red circles — try turning out the second you ping.",
    },
    {
      zh: "航空深弹一波接一波全吃满了，水下躲红圈不能靠硬扛。",
      en: "Ate wave after wave of depth charge airstrikes — dodge instead of face-tanking ASW.",
    },
    {
      zh: "被对面驱逐骑脸丢深弹带走，下次看到驱逐冲过来早点拉距离。",
      en: "Got run down by a DD's depth charges — keep an exit lane open before they close in.",
    },
    {
      zh: "海面深水炸弹跟下饺子似的，你在下面一动不动全盘笑纳了。",
      en: "Sat right under the depth charge carpet — throttle jukes save hulls underwater.",
    },
    {
      zh: "{ship}刚露声纳印子就被三家空袭秒溶，以后发完脉冲赶紧挪窝。",
      en: "{ship} got deleted by triple ASW right after pinging — never linger on your ping mark.",
    },
    {
      zh: "漏油了还舍不得交损管，结果被对面顺着油迹一顿精准轰炸。",
      en: "Letting an oil leak trail behind you invites free ASW drops — patch it or break away.",
    },
    {
      zh: "这局反潜机砸得你满头包，离对面密集火力圈稍微远点再动手。",
      en: "Red ASW rained all over you — avoid pinging inside three overlapping airstrike ranges.",
    },
    {
      zh: "红圈都在头顶亮半天了还不打满舵，船体可扛不住几轮深弹。",
      en: "Red circles were screaming overhead — throw the rudder hard the moment planes roll in.",
    },
    {
      zh: "被对潜监控一照就原地懵圈，吃满一套航空深弹直接回港。",
      en: "Enemy sub surveillance lit you up and ASW finished the job — watch their sub timer.",
    },
    {
      zh: "在战列舰反潜射程里疯狂按声纳，纯属给对面送空袭靶子。",
      en: "Spamming pings inside BB ASW range is basically calling airstrikes on yourself.",
    },
    {
      zh: "深弹水花全炸在你腰子上，变深配合转向才能甩掉空袭。",
      en: "Depth charges hammered your hull — pair depth changes with turns to throw off drops.",
    },
    {
      zh: "油迹拖得比高速路还长，对面不用声纳都能精准定位你。",
      en: "Your oil slick painted a highway for red planes — dodge early so you never start leaking.",
    },
    {
      zh: "这局成了敌方全队的炸鱼快乐源泉，下次放完脉冲立刻倒车溜。",
      en: "Red team went fishing on your hull — try reversing or cutting hard after every ping.",
    },
    {
      zh: "{ship}在水下被深弹震得七荤八素，走位别太耿直容易被预判。",
      en: "{ship} got rattled nonstop by depth charges — break up your pathing so drops miss.",
    },
    {
      zh: "刚躲过第一波红圈又自己撞进第二波，转舵节奏还得再练练。",
      en: "Dodged the first airstrike only to steer into the second — watch the follow-up drop.",
    },
    {
      zh: "敌方轻巡骑着水听追上来丢深弹，靠近反潜强的船记得提前绕。",
      en: "A hydro cruiser ran you down with depth charges — give strong ASW ships wider berth.",
    },
    {
      zh: "水下进水加漏油双Buff拉满，损管交早了后面只能干挨炸。",
      en: "Flooding and leaking oil with DCP on cooldown — save your repair for the real hit.",
    },
    {
      zh: "老是在同一片水域反复发脉冲，对面空袭闭眼盲砸都能中。",
      en: "Pinging from the same spot over and over lets reds blind-drop you for free.",
    },
    {
      zh: "这波进敌人堆里硬吃六波空袭，潜艇真不是用来扛伤的。",
      en: "Soaked six ASW drops in the middle of their flank — subs aren't built to tank.",
    },
    {
      zh: "连吃深弹直接被炸成海底观光车，少在人堆里暴露声纳位置。",
      en: "Depth-charged straight to the seabed — pick quieter angles before revealing your ping.",
    },
    {
      zh: "对面反潜机飞过来像回家一样准，你这直线巡航太配合了。",
      en: "Enemy ASW planes had you on speed dial — stop cruising in straight lines.",
    },
    {
      zh: "还没来得及还手就被航空深弹点名送走，进场前先看周围几条船。",
      en: "Deleted by airstrikes before doing damage — check how many ASW ranges overlap first.",
    },
    {
      zh: "{ship}被深弹砸得东倒西歪，下次卡着反潜射程边沿骚扰更安全。",
      en: "{ship} took a beating from depth charges — poke from the edge of ASW range instead.",
    },
    {
      zh: "水下挨炸的时候光顾着下潜忘了转向，红圈照样糊你一脸。",
      en: "Diving deeper alone won't save you from ASW — turn off your line at the same time.",
    },
    {
      zh: "这局帮对面完成了反潜日常任务，记住发完声纳别原地发呆。",
      en: "Helped the red team finish their ASW missions — move the instant you send a ping.",
    },

    // Running out of battery / poor dive capacity management
    {
      zh: "电量条彻底见底被迫浮尸，下次别在安全区也一直潜着赶路。",
      en: "Ran the battery bone dry and got forced up — stay surfaced while rotating in safe water.",
    },
    {
      zh: "{ship}开局没打架就把电耗光了，真到拼命时连潜都潜不下去。",
      en: "{ship} burned through dive capacity before the fight even started — save it for combat.",
    },
    {
      zh: "氧气槽归零那刻正好撞进人堆，这波控电属实有点惊险。",
      en: "Hit zero battery right in the middle of the red flank — always keep a reserve to escape.",
    },
    {
      zh: "一路憋着气跑图，到了前线只剩十秒电量怎么打团啊。",
      en: "Drove across the map underwater and arrived with ten seconds of battery left.",
    },
    {
      zh: "电量见红了还在往前硬顶，早点拉出点亮圈回口电多好。",
      en: "Kept pushing on a red battery bar — disengage early to recharge safely.",
    },
    {
      zh: "残局本来能秀的，结果电量耗尽被迫上浮直接白给。",
      en: "Had a great late-game angle until the empty battery forced you up to die.",
    },
    {
      zh: "光顾着盯目标忘了看电量条，浮出水面那一刻对面全笑了。",
      en: "Tunnel-visioned the target and forgot the dive timer — reds loved the free surface.",
    },
    {
      zh: "没电了还往敌方腹地钻，真把自己当水面驱逐舰开了呀。",
      en: "Pushed deeper into red space with an empty battery — you aren't a gunboat DD.",
    },
    {
      zh: "{ship}这局全程在电量红线蹦迪，有空找个山后浮起来充充电吧。",
      en: "{ship} lived on battery fumes all game — duck behind cover and top it off.",
    },
    {
      zh: "过早深潜躲寂寞，等对面驱逐冲脸时电量刚好清零。",
      en: "Dove way too early on nothing, then ran dry the second a DD rushed you.",
    },
    {
      zh: "电池亏空得比手机还快，没事别老挂在潜望镜深度发呆。",
      en: "Drained your battery faster than an old phone — surface when nobody is in spotting range.",
    },
    {
      zh: "进场前电量就没剩多少，打一半被迫上浮换气直接变活靶。",
      en: "Started the brawl half-empty and had to blow ballast mid-fight as a sitting duck.",
    },
    {
      zh: "忘记看右上角电量警告，强行上浮给对面战列送了波免费经验。",
      en: "Missed the low-battery warning and popped up as free XP for enemy BBs.",
    },
    {
      zh: "水下蹲太久把氧气耗干了，合理利用水面隐蔽能省一大半电。",
      en: "Camped submerged till the tank ran dry — use your surface concealment to save juice.",
    },
    {
      zh: "本来能轻松撤退的局，愣是因为没电被迫留在原地挨齐射。",
      en: "An easy getaway turned into a dev strike because the dive bar hit zero.",
    },
    {
      zh: "控电有点太奔放了，至少留够半分钟电量当保命底牌吧。",
      en: "Loose battery management today — keep at least 30 seconds banked as an escape fund.",
    },
    {
      zh: "{ship}电量归零自动浮起那一幕，对面全员切HE表示欢迎。",
      en: "The moment {ship} auto-surfaced on zero battery, every red ship swung their guns over.",
    },
    {
      zh: "在没人的边线潜了半天，进战区直接亏电开局有点伤。",
      en: "Stayed underwater on an empty flank and showed up to the fight already out of air.",
    },
    {
      zh: "每次交火都差那十秒电量逃生，平时多养成安全回电的习惯。",
      en: "Short by ten seconds of battery to escape — build the habit of topping up between runs.",
    },
    {
      zh: "氧气条比血条掉得还快，多用海面航行赶路别白烧电量。",
      en: "Your dive timer dropped faster than your HP — cruise surfaced when no reds can spot you.",
    },
    {
      zh: "水下追船追到电量见底，猎人瞬间变猎物属实尴尬。",
      en: "Chased a ship underwater until the battery died — hunter turned into prey real quick.",
    },
    {
      zh: "这波没算好回程电量，咬完一口发现自己根本游不回去了。",
      en: "Forgot to budget battery for the exit — bit off more flank than you could swim back from.",
    },

    // Surfacing in front of the enemy / bad stealth & positioning
    {
      zh: "一头浮在敌方巡洋舰炮口底下，这波贴脸送温暖对面笑纳了。",
      en: "Surfaced straight under red cruiser guns — check the minimap before blowing ballast.",
    },
    {
      zh: "{ship}直接在水面和敌方驱逐脸贴脸，潜艇内战可拼不过主炮啊。",
      en: "{ship} popped up face-to-face with a red DD — you won't win that gunfight.",
    },
    {
      zh: "没看小地图就贸然上浮，瞬间亮起四五个集火数字直接蒸发。",
      en: "Surfaced without checking the minimap and instantly got priority-targeted into oblivion.",
    },
    {
      zh: "在人家雷达和水听范围里大摇大摆上浮，真不怕挨一轮HE啊。",
      en: "Popping up inside radar and hydro range is a quick ticket back to port.",
    },
    {
      zh: "浮出水面正好撞进对面大部队怀里，这登场方式太高调了。",
      en: "Broke the surface right in front of the whole red lemming train — brutal timing.",
    },
    {
      zh: "隐蔽圈里还有敌船呢就急着上浮换气，瞬间被齐射教做人。",
      en: "Rushed to surface while reds were still inside your detection ring — instant punish.",
    },
    {
      zh: "开局一头扎进敌方人群深处，队友离你十万八千里根本救不了。",
      en: "Overextended deep into red territory with zero backup — stay closer to friendly support.",
    },
    {
      zh: "{ship}水上裸奔被对面当成脆皮小艇一轮秒，隐蔽优势全丢了。",
      en: "{ship} got caught running on the surface and melted in one salvo — respect your conceal.",
    },
    {
      zh: "明知对面有雷达船还往点中心直冲，亮出来连下潜都来不及。",
      en: "Drove straight into a radar cruiser's cap — got lit before you could even dive.",
    },
    {
      zh: "山后刚一露头就和敌方战列四目相对，这波转角遇到爱太痛了。",
      en: "Rounded an island surfaced into a waiting BB — scout with periscope depth first.",
    },
    {
      zh: "被飞机顺路点亮还舍不得下潜，几轮跨图炮弹直接教你低调。",
      en: "Stayed surfaced under enemy planes and ate cross-map salvos — dive when aircraft close in.",
    },
    {
      zh: "跑到地图边缘观光了一整局，等想回来参团胜负早就定了。",
      en: "Spent half the match sightseeing on the map border while the flank got decided.",
    },
    {
      zh: "在敌方航母飞机头顶大咧咧上浮，这不是主动举手求点亮嘛。",
      en: "Surfacing right under CV planes is basically waving a flare at the red team.",
    },
    {
      zh: "一头撞进敌方潜艇的对潜监控圈里，进场前先算算对面鱼在哪。",
      en: "Walked straight into enemy sub surveillance — track the opposing sub before pushing.",
    },
    {
      zh: "{ship}浮起来想抢残血，结果反被对面三艘船集火收掉。",
      en: "{ship} surfaced to chase a low-HP kill and got crossfired by three ships instead.",
    },
    {
      zh: "贴脸强行上浮想玩近身肉搏，潜艇那点血皮经不起这么折腾。",
      en: "Trying to brawl on the surface with submarine HP is a bold move that rarely pays off.",
    },
    {
      zh: "走位太孤立，一旦亮了连帮你挡枪的队友都找不到。",
      en: "Isolated yourself far from the team — once spotted, nobody could cover your retreat.",
    },
    {
      zh: "刚出烟雾和山体掩护就上浮，对面架好的炮管正好等你露头。",
      en: "Popped up the second you left island cover — red guns were pre-aimed waiting for you.",
    },
    {
      zh: "开局直接和敌方驱逐拼点位，潜艇前期还是先保命找机会稳妥。",
      en: "Early cap brawls with enemy DDs are rough for subs — play safer until their screen thins.",
    },
    {
      zh: "明明可以潜望镜偷看偏要浮水面硬看，多挨的那几轮炮弹血亏。",
      en: "Checked the corner surfaced instead of at periscope depth and paid in half your HP.",
    },
    {
      zh: "一浮水面就是全场焦点，下次先确认周围六公里干净再露头。",
      en: "Instant celebrity the moment you surfaced — make sure your detection ring is clear first.",
    },
    {
      zh: "绕后绕太深直接脱节，队友打完团你才刚游过半场。",
      en: "Flanked so wide you missed the whole brawl — tighter routes keep you in the action.",
    },

    // Sonar pings missing / spamming pings recklessly
    {
      zh: "声纳脉冲疯狂描边，对面船身周围一圈水花偏偏没挂上标。",
      en: "Sonar pings drew an outline around the red ships without landing a single lock.",
    },
    {
      zh: "{ship}这声纳按得比打字还勤快，不仅全歪还把位置全卖了。",
      en: "{ship} spammed sonar nonstop — missed the targets and broadcast your exact position.",
    },
    {
      zh: "对着山体一顿狂Ping，石头可不会吃你的制导雷啊。",
      en: "Pinged straight into islands — rocks don't take torpedo damage, check line of sight.",
    },
    {
      zh: "还没放雷就先瞎按三发声纳，等于提前通知对面准备扭雷加叫空袭。",
      en: "Pinging three times before launching just warns them to turn and queue up ASW.",
    },
    {
      zh: "声纳预判量差了一截，脉冲老是从敌舰屁股后面擦过去。",
      en: "Pings kept sailing behind their stern — give moving targets a touch more lead.",
    },
    {
      zh: "对面损管还亮着呢你狂补脉冲，白白暴露自己换了个寂寞。",
      en: "Kept pinging right into an active DCP — wait it out instead of giving away your spot.",
    },
    {
      zh: "极限距离盲目按声纳，既难中标又把自己的红标印在海面上。",
      en: "Max-range blind pings rarely land and still stamp a huge target over your hull.",
    },
    {
      zh: "二连Ping永远差那临门一脚，第一发中了第二发直接飞向大海。",
      en: "Landed the first ping and sent the follow-up into outer space — steady your aim.",
    },
    {
      zh: "按声纳之前先看看对面有没有在转舵，不然脉冲全给空气标上了。",
      en: "Check if they're turning before pinging so your sonar stops locking empty ocean.",
    },
    {
      zh: "{ship}这脉冲像在放礼花，亮了一海面唯独没亮在敌船身上。",
      en: "{ship} fired sonar pings like party streamers — flashy, loud, and nowhere near a hull.",
    },
    {
      zh: "不停乱Ping暴露了整条航线，顺便帮队友把对面反潜机全引过来了。",
      en: "Nonstop pinging drew a dotted line of your course right on the enemy minimap.",
    },
    {
      zh: "对着扭得飞起的驱逐硬Ping半天，不如换个大船目标好中多了。",
      en: "Chasing a juking DD with sonar pings is rough — save the locks for chunkier targets.",
    },
    {
      zh: "声纳一顿输出猛如虎，回头一看命中率几乎挂零。",
      en: "Furious sonar spam all match, yet barely a single ping actually stuck.",
    },
    {
      zh: "白白按了好几发空Ping，损管没骗出来反倒把自己位置交了。",
      en: "Whiffed pings didn't even bait a DCP — only handed out your coordinates for free.",
    },
    {
      zh: "没等鱼雷靠近就急着猛Ping，对面轻轻松松一个损管全消掉。",
      en: "Pinging way too early lets them clear it cleanly with DCP long before torps arrive.",
    },
    {
      zh: "脉冲总往对面船头前面飞老远，稍微收一点提前量就能挂上。",
      en: "Over-leading those sonar pings — dial the lead back a notch and they'll connect.",
    },
    {
      zh: "声纳CD一好就忍不住按，克制一下手速生存率立马翻倍。",
      en: "Hitting sonar off cooldown gets you bombed — patience keeps both you and your aim sharp.",
    },
    {
      zh: "这波隔山盲Ping纯靠缘分，结果缘分全砸在了礁石上。",
      en: "Blind pings into island gaps mostly just harassed the local rocks.",
    },
    {
      zh: "一发脉冲没中还站在原地连发三发，对面空袭简直笑开花。",
      en: "Missed one ping and stayed parked to fire three more — an ASW dream come true.",
    },
    {
      zh: "声纳命中率有点下饭，多瞄船体中段比死磕船头稳得多。",
      en: "Rough ping accuracy today — aiming center-mass beats whiffing off the bow.",
    },
    {
      zh: "{ship}整局像在海里开声纳演唱会，动静挺大但一个标都没挂稳。",
      en: "{ship} threw a whole sonar concert underwater without landing a solid double lock.",
    },
    {
      zh: "对面早交完损管跑远了你才补上声纳，这反射弧有点慢半拍。",
      en: "Follow-up pings came in late after they already turned out — tighten up the timing.",
    },
    {
      zh: "光按声纳吓唬人但没雷跟上，对面看穿套路就不理你了。",
      en: "Empty pings with no torps in the water stop scaring people pretty fast.",
    },
    {
      zh: "想玩高级双Ping结果两发全歪，不如先老老实实练稳第一发。",
      en: "Whiffed both shots chasing the double ping — lock down the first ping cleanly first.",
    },

    // Torpedoes hitting nothing / wasted salvos / bad aim
    {
      zh: "鱼雷撒满整片大海，偏偏每颗都跟对面船体保持社交距离。",
      en: "Filled the ocean with torps that politely kept social distance from every red hull.",
    },
    {
      zh: "{ship}这局的鱼雷全去喂海豚了，下次拉近点距离再放命中率高得多。",
      en: "{ship}'s torps mostly fed the fish — closing the gap makes landing salvos way easier.",
    },
    {
      zh: "对着拖刀跑路的船追着放雷，鱼雷游到没油都追不上人家屁股。",
      en: "Launching at kiting ships running away burns torps that expire miles behind them.",
    },
    {
      zh: "制导雷刚游到半路对面一交损管，整组雷直接集体迷路看风景。",
      en: "They DCP'd mid-run and your homing torps wandered off into open ocean.",
    },
    {
      zh: "直雷全砸在岛屿边缘当拆迁队了，出手前多留意小地图岛影。",
      en: "Half those unguided salvos tried to sink an island — check the lane before launching.",
    },
    {
      zh: "近距离贴脸放雷结果还在保险距离内，砸了个哑弹太心碎了。",
      en: "Point-blank torps hit before arming distance — give them a bit more room to arm.",
    },
    {
      zh: "鱼雷管一直空转，等真有大船送侧身时手里一颗雷都没剩。",
      en: "Dumped tubes on low-percentage shots and had nothing loaded when a broadside appeared.",
    },
    {
      zh: "对着正在大转向的轻巡盲甩直雷，结果一颗都没擦到边。",
      en: "Dumb-firing into a nimble cruiser mid-turn rarely connects — wait for them to commit.",
    },
    {
      zh: "{ship}这轮声导雷锁都没锁住就撒出去，全当给对面海面画线条了。",
      en: "{ship} sent homing torps out without a lock and just drew pretty wakes in the water.",
    },
    {
      zh: "一梭子鱼雷齐刷刷从对面船头前擦过，预判稍微多算了两秒。",
      en: "Whole salvo slid right past their bow — dial back the lead just a touch.",
    },
    {
      zh: "一梭子鱼雷全漏在敌船屁股后面，下次对着加速船多给点提前量。",
      en: "Salvo trailed right behind their stern — lead accelerating targets a little further.",
    },
    {
      zh: "光顾着极限距离丢缘分雷，游过去半分钟对面早就换线了。",
      en: "Max-range prayer torps give the red team half a minute to sail somewhere else.",
    },
    {
      zh: "想玩贴脸雷结果角度太歪，全从侧面空海溜走了。",
      en: "Went for the close-range ambush and angled wide — empty ocean took the hit.",
    },
    {
      zh: "每次放完鱼雷就光速下潜躲着，也不补个声纳帮制导雷拐弯。",
      en: "Dropped homing torps and dove away without ever giving them a ping to track.",
    },
    {
      zh: "雷阵铺得挺唬人，可惜全是顺着对方船体平行滑过去的。",
      en: "Those spreads ran parallel to their hull — cut across their course instead of chasing it.",
    },
    {
      zh: "对着带水听的船老远放直雷，人家提前三公里就悠哉扭开了。",
      en: "Long-range unguided torps into a hydro ship are an easy dodge — force turns or ping late.",
    },
    {
      zh: "{ship}这局的鱼雷命中率实在感人，挑那些卡山慢船下手更好刷伤害。",
      en: "Rough torp hit rate in {ship} — target slow pushers or island campers for cleaner hits.",
    },
    {
      zh: "尾雷随便乱甩一通全打空，留着防追兵的时候反倒进入装填。",
      en: "Wasted your stern tubes on nothing and had them reloading when someone rushed you.",
    },
    {
      zh: "明明是制导雷却总在对方损管好了的时候放，等于白送躲雷时间。",
      en: "Launching homing salvos right into a ready DCP makes them way too easy to shake.",
    },
    {
      zh: "鱼雷全都撞进了友军已经打沉的残骸里，下次早点切目标吧。",
      en: "Torps arrived just in time to hit a sinking wreck — switch targets a bit sooner.",
    },
    {
      zh: "一局放出去几十颗雷几乎全在水里泡澡，找个好切入角比狂撒雷管用。",
      en: "Dozens of torps went swimming for nothing — a better flank angle beats spamming tubes.",
    },
    {
      zh: "老爱在正前方迎头对射鱼雷，侧面交叉角才能让对面躲无可躲。",
      en: "Firing nose-on is easy to comb — get on their broadside so spreads actually stick.",
    },
    {
      zh: "攒了半天全管齐射结果对面一减速全空了，分批错开打更稳。",
      en: "Dumped every tube at once and a simple throttle drop dodged it all — stagger your launches.",
    },
    {
      zh: "这波鱼雷全给太平洋做了贡献，调整一下距离和锁头节奏下把就能中。",
      en: "Those torps donated their lives to the open sea — tighten up range and pings next match.",
    },
  ],
};
