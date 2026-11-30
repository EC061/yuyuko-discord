import type { Line, Tone } from "./types";

export const SHIP_BATTLESHIP: Record<Tone, Line[]> = {
  positive: [
    // Frontline tanking & being the wall
    {
      zh: "前排抗线稳如泰山，队友在你身后输出太安心了。",
      en: "Held the front line like a fortress—your team had all the room in the world to farm.",
    },
    {
      zh: "这波扛伤堪称叹息之墙，对面打半天全是跳弹。",
      en: "Absolute brick wall out there; red shells just bounced off you all match.",
    },
    {
      zh: "顶着集火硬抗住整条战线，战列舰的担当拉满了。",
      en: "Ate focus fire for the whole flank and never blinked—textbook battleship play.",
    },
    {
      zh: "把血池和大保健全换成了战线空间，这波血赚。",
      en: "Traded every drop of HP and every heal for map control, and it was worth every point.",
    },
    {
      zh: "这艘{ship}往点前一横，对面全线瞬间不敢动了。",
      en: "Parking {ship} in front of the cap froze the entire red flank cold.",
    },
    {
      zh: "一个人吃下对面大半火力，给巡洋舰创造了完美输出环境。",
      en: "Soaked half the red team's salvos so your cruisers could cook in peace.",
    },
    {
      zh: "损管和大保健交得恰到好处，硬生生把对面洗绝望了。",
      en: "Clean DCP and heal discipline—the enemy HE spammers must be fuming.",
    },
    {
      zh: "别人打战列怕掉血，你用血条给全队撑起一片天。",
      en: "Most BBs hoard HP; you spent yours to carry the whole flank.",
    },
    {
      zh: "这把抗线节奏教科书级别，进退有度完全不白给。",
      en: "Masterclass in tanking—pushed in when needed, went dark before melting.",
    },
    {
      zh: "你开{ship}顶在前面，队友看一眼小地图就觉得稳了。",
      en: "Seeing {ship} anchoring the front on the minimap is pure comfort for a team.",
    },
    {
      zh: "顶着火海稳稳扛住压力，这才是真男人该开的战列舰。",
      en: "Stood tall through a rain of fire and held the line like a proper dreadnought.",
    },
    {
      zh: "把全场的潜在伤害全揽在自己身上，铁壁勋章实至名归。",
      en: "Magnetized every red gun on the flank and shrugged off millions in potential.",
    },
    {
      zh: "血量控得太精细了，残血还能靠大保健续命接着抗。",
      en: "Squeezed every last HP out of those heals and stayed in the fight till the end.",
    },
    {
      zh: "这局你就是这条边路的定海神针，对面死活推不过来。",
      en: "You were the anchor on that flank—red team couldn't budge you an inch.",
    },
    {
      zh: "抗伤拉满还活到最后，{ship}的装甲被你用出了花。",
      en: "Tanked like a raid boss and still survived—{ship}'s armor worked overtime.",
    },
    {
      zh: "该吃伤害的时候绝不怂，全队都欠你一句谢谢老板。",
      en: "Stepped up to take the hits when it mattered; your cruisers owe you a drink.",
    },
    {
      zh: "硬顶着对面两艘战列加巡洋的集火没倒，太离谱了。",
      en: "Held off a whole red division solo without folding—built different.",
    },
    {
      zh: "没白瞎这身厚装甲，前排抗线给足了队友安全感。",
      en: "Actually put that battleship armor to work instead of keeping the paint fresh.",
    },
    {
      zh: "能抗能打还不贪，这才是战列玩家梦寐以求的好大哥。",
      en: "Tanked hard, hit harder, never got greedy—the BB teammate everyone queues for.",
    },
    {
      zh: "对面集火你半天，结果战线纹丝不动，心态直接炸了。",
      en: "Red team threw everything at you and still lost the flank—pure tilt fuel.",
    },
    {
      zh: "用{ship}的船头硬接成吨炮弹，对面AP全成刮痧。",
      en: "{ship} ate mountains of AP off the bow and turned it all into harmless pings.",
    },
    {
      zh: "关键时刻顶上去帮残血队友挡刀，这波格局直接拉满。",
      en: "Stepped in front of your low-HP teammates to soak the heat—class act.",
    },

    // Angling, bow-in & positioning
    {
      zh: "角度摆得太丝滑了，对面大口径穿甲弹全在跳弹。",
      en: "Crisp angling all game—enemy big guns couldn't buy a full pen off you.",
    },
    {
      zh: "卖头卡点稳如老狗，对面拿你一点办法都没有。",
      en: "Parked bow-in on the key lane and dared the red team to do something about it.",
    },
    {
      zh: "这把走位顶级理解，全程拉出致命交叉火力。",
      en: "Big-brain positioning—set up a nasty crossfire that cracked their flank wide open.",
    },
    {
      zh: "该卖头卖头、该拖刀拖刀，对距离和隐蔽的把控绝了。",
      en: "Bow-in when holding, kiting when outnumbered—flawless range and concealment control.",
    },
    {
      zh: "卡山挡住对面交叉火力，只和眼前目标单挑，太老道了。",
      en: "Used islands to isolate 1v1s and shut down red crossfires—veteran awareness.",
    },
    {
      zh: "全程没漏过一次大侧面，对面战列等了一整局都没机会。",
      en: "Never flashed flat broadside once; enemy BBs waited all match for a shot that never came.",
    },
    {
      zh: "这波拖刀拉扯把对面追击队全放风筝放死了，秀啊。",
      en: "Kited the red push to perfection and bled them dry the whole way back.",
    },
    {
      zh: "你的{ship}选位太刁钻，刚好卡在全图最让对面难受的角落。",
      en: "{ship} sat in the exact grid square that made every red ship miserable.",
    },
    {
      zh: "转场时机抓得贼准，这边打穿立刻支援中路交叉火力。",
      en: "Rotated off the won flank right on cue and put mid in a brutal crossfire.",
    },
    {
      zh: "灭点回血再杀个回马枪，这战列隐蔽让你玩明白了。",
      en: "Went dark to heal up, then popped back out at full strength—clean concealment play.",
    },
    {
      zh: "扭雷扭得像条泥鳅，战列舰愣是被你开出了巡洋的灵动。",
      en: "Torpedo beats in a battleship, dodging spreads even cruisers would've eaten.",
    },
    {
      zh: "小地图意识在线，提前摆好齐射角专等对面自投罗网。",
      en: "Read the minimap two moves ahead and pre-angled for every red push.",
    },
    {
      zh: "不盲冲也不蹲坑，中近距离控场拿捏得死死的。",
      en: "Found the sweet spot at mid-range—close enough to threaten, smart enough not to suicide.",
    },
    {
      zh: "这一手卡边线斜插直接把对面阵型撕开一个口子。",
      en: "That angled flank push sliced right through the red formation.",
    },
    {
      zh: "你开{ship}的摆角教学可以录下来发B站了，一滴血不白掉。",
      en: "Could clip your {ship} angling for a YouTube guide—zero free damage given.",
    },
    {
      zh: "预判对面驱逐雷线提前变速转向，这嗅觉属实离谱。",
      en: "Smelled the DD torp lanes a mile away and throttled right past them.",
    },
    {
      zh: "站位永远在最有威胁的射界里，逼得对面全员不敢露头。",
      en: "Held a dominant firing lane that forced half the red team behind islands.",
    },
    {
      zh: "既能帮队友分担伤害又绝不送人头，站位分直接打满。",
      en: "Always in range to tank, never overextended—10/10 positioning.",
    },

    // Big main-battery salvos & citadels
    {
      zh: "主炮一响黄金万两，这把齐射准得像装了自瞄。",
      en: "Every salvo landed like a laser—did you bribe the dispersion gods today?",
    },
    {
      zh: "一发入魂送对面回港，这核心区敲得我都听见响了。",
      en: "Certified dev strike—sent them straight back to port before they could blink.",
    },
    {
      zh: "只要对面敢漏侧面，你的穿甲弹立刻教他做人。",
      en: "Any red flashing a sliver of broadside bought an instant ticket to the ocean floor.",
    },
    {
      zh: "这把散步太给面子了，每轮齐射都在帮对面做血条消失术。",
      en: "Tightest dispersion imaginable—health bars just evaporated every thirty seconds.",
    },
    {
      zh: "大口径碾压就是正义，对面卖头照样一轮抽成残血。",
      en: "Overmatch cares nothing for your bow armor—chunked them right through the nose.",
    },
    {
      zh: "{ship}的主炮今天状态爆棚，打谁谁掉半管血。",
      en: "{ship}'s main battery woke up violent today—chunking everyone in sight.",
    },
    {
      zh: "提前量算得太死，远距离抓转向照样一轮多核心。",
      en: "Nailed the lead on a turning target and racked up multi-cits from downtown.",
    },
    {
      zh: "对面巡洋舰看到你炮口转过来估计已经在敲GG了。",
      en: "Red cruisers saw your turrets swing their way and started typing GG.",
    },
    {
      zh: "扣住齐射专门抓对面亮肚子的瞬间，这耐心顶级。",
      en: "Held your shot for the exact moment they turned out—ice-cold trigger discipline.",
    },
    {
      zh: "黑牌拿到手软，对面整局都在防你的穿甲弹。",
      en: "Handing out citadels like candy—red team spent the whole match terrified of your AP.",
    },
    {
      zh: "一轮满伤直接把对面满血主力打到怀疑人生。",
      en: "One massive volley turned a full-HP ship into a floating wreck.",
    },
    {
      zh: "这炮术没得黑，盲烟都能一轮把对面抽出来。",
      en: "Insane gunnery—even blind-firing into smoke paid off with chunky hits.",
    },
    {
      zh: "装填一好就有一艘红船遭殃，输出压迫感拉满。",
      en: "Every reload cycle spelled bad news for someone on the red team.",
    },
    {
      zh: "这艘{ship}的炮弹像长了眼睛，专门往对面核心区里钻。",
      en: "{ship}'s shells practically steered themselves straight into enemy citadels.",
    },
    {
      zh: "抓对面卡山露出的半个船头都能一轮收掉，真狠。",
      en: "Clipped a nose peeking past an island and deleted them anyway—filthy shot.",
    },
    {
      zh: "穿甲弹和高爆弹切得极其合理，什么角度吃什么弹安排得明明白白。",
      en: "Smart ammo switching—punished broadsides with AP and roasted angled bows when needed.",
    },
    {
      zh: "一轮齐射直接改写边路战局，这就是大口径的绝对话语权。",
      en: "One monster salvo swung the whole flank—nothing speaks louder than big guns.",
    },
    {
      zh: "弹道预判精准到帧，高速驱逐也挨了你一轮重创。",
      en: "Even the speedy red DDs caught a brutal volley from that crisp lead.",
    },
    {
      zh: "对面以为距离够远就安全了，结果照样被你跨图点名。",
      en: "They thought range would keep them safe—your long-range AP said otherwise.",
    },
    {
      zh: "这把炮口就没冷过，每轮落地都是对面一阵哀嚎。",
      en: "Barrels stayed glowing hot all match—every splash meant another chunk gone.",
    },
    {
      zh: "精准集火残血和关键目标，炮弹一发都没浪费在刷水伤上。",
      en: "Zero wasted salvos on useless farming—you erased the high-value threats first.",
    },
    {
      zh: "你开{ship}这一轮毁灭打击太解压了，血压瞬间降下来了。",
      en: "Watching {ship} land a clean dev strike like that is pure dopamine.",
    },
    {
      zh: "对面稍微走神半秒就被你一轮带走，压迫感太强。",
      en: "One second of tunnel vision from the reds and your salvo ended their game.",
    },
    {
      zh: "大炮巨舰的浪漫在这一把里体现得淋漓尽致。",
      en: "Pure big-gun battleship glory—every volley felt like thunder.",
    },

    // Push timing & aggressive brawling
    {
      zh: "这波反推时机抓得绝妙，一脚油门直接碾碎对面防线。",
      en: "Timed the push to perfection—hit full ahead and steamrolled their whole line.",
    },
    {
      zh: "等对面驱逐一死立刻带队压进，果断得让人拍案叫绝。",
      en: "The second the red DD went down, you hit W and broke the stalemate.",
    },
    {
      zh: "近战狗斗毫不手软，骑脸一轮直接把对面干哑火了。",
      en: "Fearless close-quarters brawl—pulled up point-blank and shut them down.",
    },
    {
      zh: "副炮响起来那一刻，整片海域都是你的主场。",
      en: "Once the secondaries lit up, that entire cap belonged to you.",
    },
    {
      zh: "该稳的时候稳，该冲的时候一马当先，推进节奏太舒服了。",
      en: "Patient early, ruthless late—you knew the exact minute to shove in.",
    },
    {
      zh: "你开{ship}带头冲锋的气势，直接把队友的士气点炸了。",
      en: "Leading the charge in {ship} rallied the whole flank right behind you.",
    },
    {
      zh: "僵持局靠你一脚油门强行破局，这胆识真不是一般人有的。",
      en: "Broke a deadlocked match with one decisive push—huge nerve, huge payoff.",
    },
    {
      zh: "直接压进点里逼退对面大部队，这压迫感谁顶得住啊。",
      en: "Marched straight into the cap and bullied the red team right off the objective.",
    },
    {
      zh: "近距离转炮贴脸一轮带走，对面连鱼雷都没来得及撒。",
      en: "Closed the gap and deleted them at knife-fight range before they could even torp.",
    },
    {
      zh: "不蹲不怂不墨迹，看到破绽立刻推进滚雪球，太爽了。",
      en: "Spotted the opening, pressed W, and snowballed the entire match from there.",
    },
    {
      zh: "这波强行占点兼清场，硬生生把优势焊死在己方手里。",
      en: "Pushed in, cleared the cap, and slammed the door on any red comeback.",
    },
    {
      zh: "把{ship}开成了破阵先锋，对面防线在你面前跟纸糊的一样。",
      en: "Turned {ship} into a battering ram—their defensive line folded on contact.",
    },
    {
      zh: "对面本来想拖时间翻盘，结果被你一波果断推进彻底打碎幻想。",
      en: "Reds tried to stall out the clock, and your timely shove crushed that dream.",
    },
    {
      zh: "卡着对面装填间隙绕山骑脸，这近战思路太老六了。",
      en: "Rounded the island during their reload for a point-blank drive-by—diabolical.",
    },
    {
      zh: "打残一个立刻顺势往前压，把战列舰的滚雪球能力拉满。",
      en: "Chunked one ship and immediately took their space—relentless momentum.",
    },
    {
      zh: "敢打敢拼还不送死，这波推进堪称战列舰冲锋范本。",
      en: "Aggressive without throwing—textbook example of how to actually push in a BB.",
    },
    {
      zh: "你往前一顶，对面好几条船同时开始倒船，画面太美了。",
      en: "The moment you pushed up, three red ships slammed into reverse at once.",
    },
    {
      zh: "残局一波霸气强推直接收割全场，完全不给对面喘息机会。",
      en: "Closed out the late game with a fearless push that left red team zero breathing room.",
    },
    {
      zh: "趁着对面烟雾散掉直接全速压上，这嗅觉太毒辣了。",
      en: "Pounced the instant their smoke faded—ruthless read on the fight.",
    },
    {
      zh: "这才是战列舰该有的侵略性，推起来对面根本招架不住。",
      en: "That's the battleship aggression that wins games—they had no answer for your push.",
    },

    // Teamplay, presence & map control
    {
      zh: "有你在这条线坐镇，对面巡洋舰整局都不敢露头洗人。",
      en: "Your presence alone kept red cruisers hiding behind rocks all battle.",
    },
    {
      zh: "帮己方驱逐清掉对面雷达巡洋，这配合让驱逐队友感动哭了。",
      en: "Blapped the enemy radar cruiser off your DD's back—instant best-teammate award.",
    },
    {
      zh: "你往中路一站，两边战线全都在你的交叉射界之下。",
      en: "Holding central control put both red flanks in your crossfire at once.",
    },
    {
      zh: "主动帮队友拉扯火力，自己吃炮让全队舒舒服服收人头。",
      en: "Drew aggro like a pro so the rest of the squad could clean up untouched.",
    },
    {
      zh: "逼得对面不得不给你卖头、给队友漏肚子，这战术价值拉满。",
      en: "Forced reds to bow-in to you and flash broadside to your team—pure chess.",
    },
    {
      zh: "这把{ship}的控图能力太强了，大半张地图都是你的禁飞区。",
      en: "{ship} locked down half the map—every open lane was a no-go zone for reds.",
    },
    {
      zh: "绝不贪残血人头，专挑威胁最大的目标先打残，大局观满分。",
      en: "Ignored cheap kill-steals and hammered the biggest threats first—elite macro.",
    },
    {
      zh: "劣势边路硬是靠你一个人拖住对面大部队，给另一路赢下了时间。",
      en: "Stalled the enemy lemming train on the weak flank long enough for your team to sweep.",
    },
    {
      zh: "护着己方脆皮一路推平，有你当盾牌巡洋队友太幸福了。",
      en: "Escorted your squishy cruisers straight into victory—every cruiser main's dream BB.",
    },
    {
      zh: "对面每次想进点偷分都被你一轮轰回去，守点铁门神。",
      en: "Reset the cap every single time the reds tried to sneak it—unbreakable goalkeeper.",
    },
    {
      zh: "这把把战列舰的威慑力发挥到了极致，光存在感就赢一半。",
      en: "Weaponized your battleship presence—just being spotted there warped the whole match.",
    },
    {
      zh: "及时回防家里救火，硬是把对面偷家计划按死在摇篮里。",
      en: "Rotated back to defend base right in time and shut down the red cap play.",
    },
    {
      zh: "队友亮谁你打谁，集火响应速度比语音报点还快。",
      en: "Your team spotted it, you chunked it—focus fire on point all battle.",
    },
    {
      zh: "把{ship}当成团队支点来打，整条战线的节奏都被你带起来了。",
      en: "Played {ship} as the team's centerpiece and dictated the pace of the whole flank.",
    },
    {
      zh: "既能兜底又能破局，这种战列舰队友来多少都不嫌多。",
      en: "Stabilized the flank and broke it open—can we clone this BB for every lobby?",
    },
    {
      zh: "没被对面风筝牵着鼻子走，始终盯着地图目标打，非常清醒。",
      en: "Didn't chase kiting bait to the corner—stayed locked onto the objectives that mattered.",
    },
    {
      zh: "一波漂亮的协同推进直接打穿半场，团队配合赏心悦目。",
      en: "Synced your push with your flankmates and rolled right through the red line.",
    },
    {
      zh: "全程在线不摸鱼，从开局到终场每一分钟都在制造压力。",
      en: "Relentless pressure from minute one to the buzzer—zero wasted minutes.",
    },

    // Ship-focused {ship} hype & general BB mastery
    {
      zh: "这艘{ship}在你手里简直就是移动堡垒，攻防一体无懈可击。",
      en: "In your hands, {ship} plays like a floating citadel—all offense, all defense.",
    },
    {
      zh: "把{ship}的性能压榨到了百分百，这熟练度一看就是老舰长。",
      en: "Squeezed every ounce of power out of {ship}—clearly not your first rodeo.",
    },
    {
      zh: "看你开{ship}打这把，我都想立刻回港口把同款开出来练练。",
      en: "Watching you pilot {ship} like that makes me want to queue mine right now.",
    },
    {
      zh: "水表先放一边，这把{ship}的战列基本功扎实得没话说。",
      en: "Stats aside, your battleship fundamentals in {ship} were rock solid.",
    },
    {
      zh: "抗伤、输出、控场三开花，这局战列舰玩得太通透了。",
      en: "Tanked, slapped, and controlled the map—complete battleship masterclass.",
    },
    {
      zh: "如果每局战列舰都像你这么打，野队体验直接起飞。",
      en: "If every Random Battles BB played like this, the queue would be paradise.",
    },
    {
      zh: "这把{ship}打出了紫表大佬的风范，每个决策都透着老练。",
      en: "Unicum energy in {ship}—every turn, heal, and salvo looked calculated.",
    },
    {
      zh: "大船开出了细腻活，节奏、走位、炮术全员在线。",
      en: "Finesse in a heavy hull—your timing, positioning, and aim were all dialed in.",
    },
    {
      zh: "用实力证明什么叫真正的海上霸主，这把{ship}太有排面了。",
      en: "Reminded the whole lobby why {ship} is feared across the seven seas.",
    },
    {
      zh: "这战列意识直接高出全场一个档次，对面全程被你牵着打。",
      en: "Played two steps ahead of the whole lobby—red team danced to your tune.",
    },
    {
      zh: "不愧是主力舰，关键团战你一发力局势立马明朗。",
      en: "True capital ship impact—the second you stepped in, the fight tilted hard.",
    },
    {
      zh: "开{ship}能打成这样，对面战列线估计已经想集体投降了。",
      en: "Putting on a clinic in {ship} like that probably tilted every red BB in the match.",
    },
    {
      zh: "从头硬气到尾，战列舰该干的脏活累活你全包了还干得极漂亮。",
      en: "Did all the heavy lifting a BB is supposed to do and made it look effortless.",
    },
    {
      zh: "这把的战列操作绝对能上集锦，攻守转换太行云流水了。",
      en: "Highlight-reel battleship play—switched from defense to offense seamlessly.",
    },
    {
      zh: "{ship}今天在你手里封神了，对面见到你的轮廓就头疼。",
      en: "{ship} was an absolute menace in your hands—red team dreaded spotting you.",
    },
    {
      zh: "稳健里带着狠劲，这战列打法既让队友安心又让对手窒息。",
      en: "Calm, disciplined, and lethal—reassuring for allies, suffocating for reds.",
    },
    {
      zh: "硬实力接管战列线，对位战列被你从头压制到尾。",
      en: "Diffed your opposite BB from start to finish—complete lane dominance.",
    },
    {
      zh: "这一局把「战列舰是队伍脊梁」这句话演活了。",
      en: "Proved all over again that a good battleship really is the backbone of the team.",
    },
  ],
  negative: [
    // Map border camping / backline sniping
    {
      zh: "全程猫在地图底线当望远镜，下把试着往前挪两格帮队友分担点火力吧。",
      en: "Camping the A-line with binoculars all game—try moving up two grid squares next match.",
    },
    {
      zh: "底线对岸狙击是挺安全，就是前排队友快被集火蒸发了。",
      en: "Sniping from the map border keeps your paint fresh while your flank gets vaporized.",
    },
    {
      zh: "满血逛街到终场，你这身厚装甲是打算留着带进下一局吗？",
      en: "Finished near full HP—were you saving that armor for the next match?",
    },
    {
      zh: "站位比自家航母还靠后，战列舰偶尔也得往前压一压呀。",
      en: "Parked behind your own CV—battleships are allowed to cross the halfway line, promise.",
    },
    {
      zh: "这把{ship}活脱脱开成了边缘OB观光船，该抗线的时候还是得顶上去。",
      en: "{ship} was on a map-border sightseeing tour—bring those guns closer to the cap next time.",
    },
    {
      zh: "二十多公里外隔岸观火，炮弹飞过去对面都吃完晚饭了。",
      en: "Lobbing shells from 24km out gives the red team time to finish dinner and dodge.",
    },
    {
      zh: "地图蓝线都要被你蹭掉漆了，往中近距离靠靠命中率会高很多。",
      en: "Nearly rubbed the paint off the map border—closing the range does wonders for accuracy.",
    },
    {
      zh: "A10战神名不虚传，下把记得把油门往前推两档。",
      en: "Certified J-line sniper this round—try tapping W a few times next game.",
    },
    {
      zh: "打完大保健还剩一排没用，血池不是拿来当收藏品的呀。",
      en: "Ended with heals still in the wrapper—your HP pool is a resource, spend it for the team.",
    },
    {
      zh: "你开{ship}离战区实在太远了，队友喊救命都得发国际长途。",
      en: "{ship} was so far back your teammates needed a long-distance call to ask for support.",
    },
    {
      zh: "战列舰蹲在巡洋舰后面黑枪，这前排和后排是不是站反了？",
      en: "Hiding behind your cruisers in a BB flips the roles backward—step up in front next match.",
    },
    {
      zh: "全程保血量保得像在打排位保星，多往前顶顶才能打开局面。",
      en: "Guarded your HP like it was Ranked star-saving—pushing up wins way more flanks.",
    },
    {
      zh: "在二十公里外摸奖实在看脸，往前压进中距离主炮才真有威慑力。",
      en: "Max-range roulette rarely pays off; mid-range is where battleship guns actually scare people.",
    },
    {
      zh: "整局没吃几发炮弹确实不掉血，但边路也被对面轻松推平了。",
      en: "Barely took a scratch, sure—mostly because the red team walked right past your flank.",
    },
    {
      zh: "边缘摸鱼虽稳妥，可队友缺的是能扛线的大哥不是观众啊。",
      en: "Border-hugging feels safe, but the squad needed a frontline tank, not a spectator.",
    },
    {
      zh: "战列舰不开去占线威慑，在底线兜风对面巡洋都笑开花了。",
      en: "Cruising the back line lets red cruisers farm for free—get up there and make them respect you.",
    },
    {
      zh: "这把{ship}的炮弹飞得比航班还久，离前线近点对面才躲不掉。",
      en: "{ship}'s shells had a layover on the way there—shorten the range and watch them connect.",
    },
    {
      zh: "猫在山后不敢露头，对面连你长什么样都没看清就把点拿了。",
      en: "Camped behind a rock so long the reds took the cap without ever seeing your hull.",
    },
    {
      zh: "留着满血打扫战场可来不及，前期就该站出来帮队友分压。",
      en: "Saving full HP for garbage time doesn't flip a match—step into the fight earlier.",
    },
    {
      zh: "大船缩在后面当狙击手，前排驱逐和巡洋真顶不住呀。",
      en: "Playing sniper from spawn leaves your DDs and cruisers out to dry—move up and soak some heat.",
    },
    {
      zh: "离点区十万八千里，下把进中场帮着架个交叉火力会舒服很多。",
      en: "Miles away from the caps—getting into mid-range for crossfires will change your games.",
    },
    {
      zh: "对面集火你队友的时候你还在后排看风景，该进场接管火力啦。",
      en: "While your flank got focused down, you were admiring the horizon—share that HP pool.",
    },
    {
      zh: "底线游龙一时爽，输完回头看伤害和抗伤都挺尴尬。",
      en: "Cruising the back border feels chill until the post-game screen shows zero tanking.",
    },
    {
      zh: "你这艘{ship}的装甲厚着呢，别怕掉漆，大胆顶上去给对面施压。",
      en: "{ship} wasn't built out of cardboard—don't be shy about scratching the paint up front.",
    },

    // Turning around at spawn / reversing / abandoning team
    {
      zh: "开局直接掉头跑路，这边路还没打就先让了一半。",
      en: "Turned tail right out of spawn—gave up half the flank before the first shot was fired.",
    },
    {
      zh: "一亮就倒船往后退，战列舰的W键可不是摆设啊。",
      en: "Slammed into reverse the second you got spotted—the W key won't bite, promise.",
    },
    {
      zh: "开局原地倒挡拉满，队友冲进去才发现大哥已经撤回基地了。",
      en: "Reversing at spawn left your flankmates pushing into a brick wall all by themselves.",
    },
    {
      zh: "刚挨了两轮洗就光速转场卖队友，稍微摆个角还能再扛很久的。",
      en: "Bailed on the flank after two HE volleys—angle up and trust your heals a bit longer.",
    },
    {
      zh: "边路队友还在苦苦支撑，你已经提前开启长途转场模式了。",
      en: "Your flank was still fighting for its life while you booked an early trip across the map.",
    },
    {
      zh: "这把{ship}开局一个潇洒掉头，直接把点区拱手让给对面了。",
      en: "That spawn U-turn in {ship} basically gift-wrapped the cap for the red team.",
    },
    {
      zh: "对面还没推过来你就先撤出射程，太给对手面子了吧。",
      en: "Retreated out of firing range before the reds even pushed—don't give them free map control.",
    },
    {
      zh: "队友顶在前面拼命，你在后面犹豫着进不进，结果把机会等没了。",
      en: "Hesitated while your team committed, and by the time you moved the window was gone.",
    },
    {
      zh: "倒船倒得比前进还熟练，下把试试先占好卡点位置再打。",
      en: "Spent more time in reverse than full ahead—grab an aggressive holding spot early next time.",
    },
    {
      zh: "一看到对面人多就全速卖线，哪怕拖刀帮着拉扯一下也好呀。",
      en: "Abandoned the weak flank at full speed—even a slow kiting retreat buys your team huge time.",
    },
    {
      zh: "开局抛下本路驱逐直接去另一侧扎堆，这条线直接变真空了。",
      en: "Ditched your spawn DD to join the lemming train—never leave a whole flank wide open.",
    },
    {
      zh: "前排一倒你才想起来往前冲，这波推进稍微晚了五分钟。",
      en: "Finally pushed in right after your whole flank died—just about five minutes late.",
    },
    {
      zh: "你开{ship}跑得比脆皮巡洋还快，队友回头一看老大不见了。",
      en: "{ship} outran your own cruisers on the retreat—your team looked back and saw empty water.",
    },
    {
      zh: "战线最需要你咬住的时候选择溜走，对面顺势一路平推到底。",
      en: "Bailed right when the line needed an anchor, and the red push snowballed straight through.",
    },
    {
      zh: "全程在拖刀却没拖住任何人，反而把点位全让出去了。",
      en: "Kited so far back nobody bothered chasing you—they just took the caps instead.",
    },
    {
      zh: "别一着火就慌着掉头跑，单把火让它烧着照样能稳住阵线。",
      en: "Don't panic-turn out over a single fire—let one burn and keep holding your lane.",
    },
    {
      zh: "该压进的时候在倒车，该撤退的时候又站着不动，节奏有点拧巴。",
      en: "Reversed when it was time to push and stalled when it was time to kite—flip that timing.",
    },
    {
      zh: "开局就把船尾朝向战场，这防守姿态未免太提前了一点。",
      en: "Pointed your stern at the battle before a single shell flew—give the flank a chance first.",
    },
    {
      zh: "把队友卖得干干净净，下把记得和边路同进退呀。",
      en: "Left your flankmates hanging out to dry—stick together and trade fire as a unit next time.",
    },
    {
      zh: "对面就两条船压过来你就撤了，战列舰硬气一点完全打得过。",
      en: "Backed off from just two red ships—stand your ground next time, you had the bigger guns.",
    },

    // HE spamming in a battleship
    {
      zh: "开战列舰全程狂甩HE，对面漏大侧面都在感谢你手下留情。",
      en: "Spamming HE all game in a BB—broadside red cruisers are sending you thank-you cards.",
    },
    {
      zh: "键盘上的2号键是不是扣掉了，对面侧面都摆好了还不切AP。",
      en: "Flat broadsides were begging for AP all match—double-check that your 2 key still works.",
    },
    {
      zh: "好好的大口径战列舰愣是让你玩成了大号洗甲板巡洋舰。",
      en: "Turned a big-gun battleship into an oversized HE-spamming cruiser—load some AP!",
    },
    {
      zh: "这艘{ship}的穿甲弹在弹药库里都快发霉了，下把记得拿出来透透气。",
      en: "{ship}'s AP shells are gathering dust in the magazine—break them out on those broadsides.",
    },
    {
      zh: "对面巡洋横在面前你还在拿HE点歌，一轮AP早就送他回港了。",
      en: "Shooting HE at a flat-broadside cruiser when one AP salvo would've sent them back to port.",
    },
    {
      zh: "战列舰洗火虽然省心，但错过的核心区加起来都能绕地图一圈了。",
      en: "HE spam is comfy, sure, but you left a dozen free citadels on the table.",
    },
    {
      zh: "全自动HE模式启动，对面战列连摆角度都省了。",
      en: "Locked onto HE so hard the red BBs didn't even bother angling to you.",
    },
    {
      zh: "高爆弹刮半天蹭这点水伤，切穿甲弹抓一轮转向直接赚翻。",
      en: "Tickling armor with HE for scraps when AP on a turning ship would've chunked them hard.",
    },
    {
      zh: "你开{ship}全程喷火是挺热闹，就是大口径碾压优势全浪费了。",
      en: "Fireworks in {ship} look fun, but you threw away all that juicy AP overmatch.",
    },
    {
      zh: "除了打卖头船和驱逐，战列舰还是多拿穿甲弹讲道理更管用。",
      en: "Save the HE for bow-in tanks and DDs—AP is how a battleship actually ends fights.",
    },
    {
      zh: "满场飘着你的HE橘色火球，对面损管甚至都没觉得有压力。",
      en: "Lobbing HE every thirty seconds isn't scary—red team barely felt pressured to DCP.",
    },
    {
      zh: "好不容易抓到对面侧面，结果飞过去一轮高爆弹，太可惜了。",
      en: "Caught someone totally broadside and hit them with HE—painful missed dev-strike moment.",
    },
    {
      zh: "真别把战列舰当纵火犯打，大管子装AP一发入魂不香吗？",
      en: "Stop cosplaying an arsonist cruiser—nothing beats slapping a cruiser with BB AP.",
    },
    {
      zh: "三十秒装一轮就为了点一把小火，这性价比属实有点低。",
      en: "Waiting thirty seconds per reload just to fish for one fire is a rough trade—swap to AP.",
    },
    {
      zh: "对面露肚子你打HE，下次记着提前切弹，核心区就在眼前。",
      en: "Saw a broadside and still fired HE—pre-load AP when you spot them starting to turn.",
    },
    {
      zh: "这把对HE的执念太深了，试试穿甲弹你会发现新大陆。",
      en: "Way too loyal to the 1 key this match—try AP next game and watch the damage spike.",
    },
    {
      zh: "战列舰靠HE磨血太慢了，关键时刻还是得靠AP一锤定音。",
      en: "Slow HE chip damage won't crack a flank—load AP and punch through when it counts.",
    },
    {
      zh: "开{ship}整局几乎没碰过AP，炮塔里的穿甲弹都要写联名信抗议了。",
      en: "{ship}'s AP shells are filing a union grievance after sitting unused all match.",
    },

    // Showing broadside / bad positioning / getting deleted
    {
      zh: "在公海给对面战列展示完美大侧面，核心区直接被人敲成筛子。",
      en: "Showed full flat broadside in open water—red BBs thanked you for the free citadels.",
    },
    {
      zh: "顶着对面大管子强行调头，那一瞬间全身装甲区都在发光。",
      en: "Turned broadside right in front of big guns—you practically painted a target on your citadel.",
    },
    {
      zh: "这把{ship}走位有点头铁，一个人冲进交叉火力里直接融化了。",
      en: "{ship} sailed straight into a nasty crossfire and melted—check the minimap before pushing.",
    },
    {
      zh: "明知前面有驱逐还走直线不减速，鱼雷不找你找谁呀。",
      en: "Sailed in a straight line toward a known DD—basically sent the torps an RSVP.",
    },
    {
      zh: "一点着单火就秒交损管，结果下一轮三把火直接烧回港口。",
      en: "Instantly DCP'd a single fire, then ate a perma triple-fire right after—save that button!",
    },
    {
      zh: "开局太上头直接冲进点里一打五，队友想救都跟不上你的车速。",
      en: "YOLO'd into the cap 1v5 while your support was still two grids behind—dial back the throttle.",
    },
    {
      zh: "光顾着开镜盯眼前那条船，完全没注意侧面早被对面架死了。",
      en: "Tunnel-visioned in sniper view while another BB lined up your flat side—zoom out between shots.",
    },
    {
      zh: "摆角度只顾着防正面，结果被侧面交叉火力一轮抽掉半管血。",
      en: "Angled to one ship and gave full broadside to another—watch the crossfire lanes.",
    },
    {
      zh: "贪齐射把船身拉得太横，多开一门后炮结果赔掉半条命。",
      en: "Swung way too wide just to unmask the rear turret—never trade half your HP for two extra guns.",
    },
    {
      zh: "开{ship}卡山卡得太死，想退退不出来直接成了活靶子。",
      en: "Beached {ship} in a bad spot with no exit route—always plan your escape before parking.",
    },
    {
      zh: "大侧面逛街堪称战列禁忌，下把转向记得等对面刚开完炮或灭点。",
      en: "Turning broadside while spotted is a death sentence—wait for their salvo or go dark first.",
    },
    {
      zh: "明知边路已经崩了还硬往里扎，这波属于纯纯给对面送温暖。",
      en: "Pushed straight into a collapsing flank alone—recognize when it's time to kite and stall.",
    },
    {
      zh: "被火烧得正欢还不拉距离灭点，硬扛着活活被洗成烤全羊。",
      en: "Sat spotted getting roasted instead of dropping concealment to heal—use your stealth window.",
    },
    {
      zh: "走位太靠外圈结果被岛挡得自己开不了炮，光挨打不还手太亏了。",
      en: "Parked where islands blocked your own guns while reds still had angles on you.",
    },
    {
      zh: "吃了一排又一排鱼雷，战列舰平时多变变速改改航向能少挨一半。",
      en: "Ate way too much torp soup—vary your speed and heading whenever an unspotted DD is nearby.",
    },
    {
      zh: "这把{ship}的退场速度比驱逐舰还快，前期稍微稳一点再找机会冲吧。",
      en: "{ship} went back to port faster than a yolo DD—play patient early and save the brawl for mid-game.",
    },
    {
      zh: "满血一头扎进对面烟雾和副炮圈，这波勇敢过头变成白给了。",
      en: "Charged headfirst into smoke and enemy crossfire—there's a fine line between brave and throwing.",
    },
    {
      zh: "残血还硬要露头贪最后那一轮，灭点回口血明明还能接着秀。",
      en: "Kept firing at 5k HP instead of going dark to pop a heal—live to fight the next volley.",
    },
    {
      zh: "被对面风筝巡洋一路带进包围圈，下次别追着人家跑地图角啦。",
      en: "Chased a kiting cruiser straight into a trap—never follow bait to the edge of the map.",
    },
    {
      zh: "转向时机选得太惊险，正好把肚子递到对面装填好的主炮嘴边。",
      en: "Timed your turn right as the red BB finished reloading—count their 30-second cycle next time.",
    },

    // Missing salvos / whiffing / aim & target selection
    {
      zh: "这把炮弹全在给海面做人工降雨，人体描边大师实锤了。",
      en: "Painted a gorgeous outline around every red ship—splashed a whole lot of ocean today.",
    },
    {
      zh: "轮轮跨射惊吓对面，伤害没打多少倒是把鱼群吓得不轻。",
      en: "Straddled every target with scary splashes—fish population took heavy losses, reds not so much.",
    },
    {
      zh: "对面都快撞山停船了你还能打飞，下把开炮前多瞄半秒吧。",
      en: "Whiffed even on a slowed-down ship—take half a second longer to check their speed next shot.",
    },
    {
      zh: "这艘{ship}的炮手今天大概忘戴眼镜了，十发有八发在洗海澡。",
      en: "{ship}'s gunners left their glasses in port—most of those volleys just watered the sea.",
    },
    {
      zh: "老盯着对面卖头战列硬刮，旁边横着的脆皮巡洋你不打他多寂寞啊。",
      en: "Bounced AP off a bow-in BB while a broadside cruiser sailed right past—check your target priority.",
    },
    {
      zh: "一轮齐射全砸山坡上了，提前瞄一眼地形线能省下好多炮弹。",
      en: "Half your salvos went straight into mountain rock—watch that terrain icon before clicking.",
    },
    {
      zh: "提前量给得太客气，炮弹全落在对面船尾后面洗尾巴了。",
      en: "Under-led nearly every shot—your shells kept landing cleanly behind their stern.",
    },
    {
      zh: "对面一扭你就全空，试着卡他转向回正那半秒再扣扳机。",
      en: "They dodged every volley—hold fire for a beat and punish them mid-turn instead.",
    },
    {
      zh: "炮弹打出去全在给对面做免费走位体检，命中率还有很大提升空间。",
      en: "Gave the red team free dodging drills all match—tighten up that lead and watch them pop.",
    },
    {
      zh: "见船就打不挑食，结果对面残血全逃走了，集火收人头更赚啊。",
      en: "Spread damage across five ships and killed none—finishing low-HP reds removes guns from the board.",
    },
    {
      zh: "一轮装填好立刻盲目交掉，稍微忍两秒等对面漏侧面不好吗？",
      en: "Fired on cooldown into angled armor—holding your salvo two seconds for the turn pays off huge.",
    },
    {
      zh: "对面驱逐亮在十公里外居然视而不见，帮队友顺手砸一轮很关键呀。",
      en: "Ignored a spotted DD at 10km—even a few BB overpens can swing the cap fight for your team.",
    },
    {
      zh: "散步今天确实有点抽象，但拉近点距离也不至于这么看天吃饭。",
      en: "RNG wasn't kind today, sure, but closing the distance cures a lot of shotgun dispersion.",
    },
    {
      zh: "你开{ship}这一局把水花特效展示得淋漓尽致，下次多往船身上招呼。",
      en: "{ship} put on a world-class water-splash show—next game, aim a hair closer to the waterline.",
    },
    {
      zh: "对着正在高速拖刀的巡洋疯狂浪费三十秒装填，换个好打的目标更划算。",
      en: "Wasted reloads chasing a max-range kiting cruiser—shoot the targets you can actually punish.",
    },
    {
      zh: "瞄水线瞄得太高全打成过穿，稍微压低一点就能摸到核心区了。",
      en: "Aimed high into the superstructure for overpens—drop your crosshair to the waterline for cits.",
    },
    {
      zh: "全场炮声隆隆气势十足，一看命中数差点笑出声。",
      en: "Thunderous salvos all match, intimidating sound effects—hit ribbon count, not so scary.",
    },
    {
      zh: "对面卡山露个小头你还死磕，转炮去打公海目标收益高得多。",
      en: "Kept pounding an island-hugging nose while open-water targets farmed for free—swap targets.",
    },
    {
      zh: "炮塔转得慢就得提前预转，这把好几次机会都错在炮口没跟上。",
      en: "Slow turrets need pre-aiming—you missed several juicy broadsides waiting on turret traverse.",
    },
    {
      zh: "炮术今天有点下饭，进训练房找找手感或者拉近射程保稳吧。",
      en: "Rough gunnery day—get a bit closer next battle so dispersion stops roasting your aim.",
    },

    // General BB playful teases & {ship} critiques
    {
      zh: "这把{ship}存在感有点稀薄，往前顶一顶对面才不敢肆无忌惮。",
      en: "{ship} was practically invisible on the flank—step up and make the red team feel your weight.",
    },
    {
      zh: "战列舰既没扛住线又没打出威慑，下把找准一个突破口狠狠发力。",
      en: "Didn't quite tank or slap this round—pick a lane and commit to owning it next match.",
    },
    {
      zh: "你开{ship}这局打得太客气了，主力舰就该拿出点霸道劲儿来。",
      en: "Way too polite in {ship} today—a battleship is supposed to bully people off the cap.",
    },
    {
      zh: "整局像在海上打卡上班，战列舰还是要主动找节奏带起推进。",
      en: "Felt like you were just clocking in—take charge of the flank and dictate the tempo next game.",
    },
    {
      zh: "大船开得太拘谨了，该卖头卡线的时候硬气一点完全不虚对面。",
      en: "Played a bit too timid for a heavy hull—angle up, hold your ground, and trade with confidence.",
    },
    {
      zh: "这把{ship}还没热身完毕对局就结束了，前期进场节奏可以再快点。",
      en: "The match ended before {ship} even warmed up—get involved in the early flank fight sooner.",
    },
    {
      zh: "明明手握重炮厚甲却打得像艘脆皮轻巡，自信顶上去呀。",
      en: "Played a thick-armored dreadnought like a glass-cannon light cruiser—trust your hull more.",
    },
    {
      zh: "对位战列都杀穿半场了你还在慢悠悠找角度，节奏得提速啦。",
      en: "Your opposite BB already swung the flank while you were still setting up—pick up the pace.",
    },
    {
      zh: "大保健、厚甲、大口径三样法宝一个都没用透，下把狠狠补回来。",
      en: "Heals, armor, and big guns all went underused—unleash the whole kit next round.",
    },
    {
      zh: "这局{ship}像是在参加海军阅兵，仪式感拉满但威慑力差了点意思。",
      en: "{ship} looked great on parade, just forgot to intimidate the red team during the fight.",
    },
    {
      zh: "全程跟着大部队在后面捡漏，偶尔也当一回带头大哥冲一冲嘛。",
      en: "Tailed behind the squad waiting for scraps—step to the front and lead the charge next time.",
    },
    {
      zh: "消耗品留了一堆带回港口，战列舰打满资源才叫物尽其用。",
      en: "Brought half your consumables back to port—use those heals and spotters to squeeze out more impact.",
    },
    {
      zh: "既怕吃雷又怕起火结果什么都不敢做，战列舰本来就是要迎着风浪打的。",
      en: "Afraid of torps and afraid of fires leaves you doing nothing—embrace the chaos and tank it.",
    },
    {
      zh: "这把{ship}的剧本稍微有点平淡，下局抓准一波推进把场子找回来。",
      en: "Quiet outing in {ship}—look for one decisive mid-game push next time to flip the script.",
    },
    {
      zh: "中盘有机会强推没果断踩油门，结果被对面拖进消耗战就难受了。",
      en: "Had a clean mid-game push window and passed it up—letting reds drag it out rarely ends well.",
    },
    {
      zh: "战列舰不是靠苟着赢比赛的，用好血量换空间才是上分密码。",
      en: "Survival alone doesn't win games in a BB—trading HP for map control is the real secret.",
    },
    {
      zh: "这局在边路有点迷路，提前看小地图规划航线能少绕好多弯。",
      en: "Seemed a bit lost on the flank—plan your route on the minimap early so you're never out of position.",
    },
    {
      zh: "开{ship}这把算是攒人品了，下把把角度摆正、往前压两步准能起飞。",
      en: "Chalk this {ship} match up as warming up—angle cleanly, push closer, and you'll fry the next lobby.",
    },
  ],
};
