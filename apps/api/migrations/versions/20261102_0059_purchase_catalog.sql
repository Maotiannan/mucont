-- Derived, transactional query helpers. No projection table, backfill or business writes.
CREATE OR REPLACE FUNCTION mucont_trim(value text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT btrim(value, E' \t\n\r\v\f' || U&'\0085\00a0\1680\2000\2001\2002\2003\2004\2005\2006\2007\2008\2009\200a\2028\2029\202f\205f\3000'); $$;
CREATE OR REPLACE FUNCTION mucont_first(doc json, keys json) RETURNS text
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$ DECLARE k text; v text;
BEGIN FOR k IN SELECT json_array_elements_text(keys) LOOP
 v := mucont_trim(doc->>k); IF coalesce(v,'') <> '' THEN RETURN v; END IF;
END LOOP; RETURN ''; END; $$;
CREATE OR REPLACE FUNCTION mucont_lookup(doc json, keys json) RETURNS json
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$ DECLARE k text; pair record; v json;
BEGIN IF json_typeof(doc) IS DISTINCT FROM 'object' THEN RETURN NULL; END IF;
FOR k IN SELECT json_array_elements_text(keys) LOOP
 IF doc::jsonb ? k THEN RETURN doc->k; END IF;
 FOR pair IN SELECT * FROM json_each(doc) LOOP
  IF json_typeof(pair.value) = 'object' THEN
   v := mucont_lookup(pair.value,json_build_array(k));
   IF v IS NOT NULL AND json_typeof(v) <> 'null' THEN RETURN v; END IF;
  END IF;
 END LOOP;
END LOOP; RETURN NULL; END; $$;
CREATE OR REPLACE FUNCTION mucont_text(doc json, keys json) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT coalesce(mucont_trim(mucont_lookup(doc,keys)#>>'{}'),''); $$;
CREATE OR REPLACE FUNCTION mucont_edited(doc json, field text) RETURNS boolean
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT EXISTS (SELECT 1 FROM json_array_elements_text(
 CASE WHEN json_typeof(doc->'__edited__')='array' THEN doc->'__edited__' ELSE '[]'::json END) AS e(value) WHERE mucont_trim(value)=field); $$;
CREATE OR REPLACE FUNCTION mucont_epoch(value text) RETURNS double precision
LANGUAGE plpgsql STABLE PARALLEL SAFE AS $$ BEGIN
 IF coalesce(mucont_trim(value),'')='' THEN RETURN 0; END IF;
 RETURN extract(epoch FROM value::timestamptz);
EXCEPTION WHEN invalid_datetime_format OR datetime_field_overflow THEN RETURN 0; END; $$;
CREATE OR REPLACE FUNCTION mucont_requirements(value json) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT coalesce(string_agg(e->>'text',E'\n'), '') FROM json_array_elements(
 CASE WHEN json_typeof(value)='array' THEN value ELSE '[]'::json END) e WHERE coalesce(mucont_trim(e->>'text'),'')<>''; $$;
CREATE OR REPLACE FUNCTION mucont_attachment_lines(doc json) RETURNS SETOF text
LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$ DECLARE g json; l json; v text;
BEGIN
 IF json_typeof(doc->'line_ids')='array' THEN
  RETURN QUERY SELECT mucont_trim(value) FROM json_array_elements_text(doc->'line_ids') WHERE coalesce(mucont_trim(value),'')<>'';
 ELSE
  FOR g IN SELECT * FROM json_array_elements(CASE WHEN json_typeof(doc->'draft'->'groups')='array' THEN doc->'draft'->'groups' ELSE '[]'::json END) LOOP
   FOR l IN SELECT * FROM json_array_elements(CASE WHEN json_typeof(g->'lines')='array' THEN g->'lines' ELSE '[]'::json END) LOOP
    v := mucont_trim(l->>'line_id'); IF coalesce(v,'')<>'' THEN RETURN NEXT v; END IF;
   END LOOP;
  END LOOP;
 END IF;
END; $$;
CREATE OR REPLACE FUNCTION mucont_casefold(value text) RETURNS text LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$ DECLARE v text := coalesce(value,''); BEGIN
 v := replace(v,'ß','ss');
 v := replace(v,'İ','i̇');
 v := replace(v,'ŉ','ʼn');
 v := replace(v,'ǰ','ǰ');
 v := replace(v,'ΐ','ΐ');
 v := replace(v,'ΰ','ΰ');
 v := replace(v,'և','եւ');
 v := replace(v,'ẖ','ẖ');
 v := replace(v,'ẗ','ẗ');
 v := replace(v,'ẘ','ẘ');
 v := replace(v,'ẙ','ẙ');
 v := replace(v,'ẚ','aʾ');
 v := replace(v,'ẞ','ss');
 v := replace(v,'ὐ','ὐ');
 v := replace(v,'ὒ','ὒ');
 v := replace(v,'ὔ','ὔ');
 v := replace(v,'ὖ','ὖ');
 v := replace(v,'ᾀ','ἀι');
 v := replace(v,'ᾁ','ἁι');
 v := replace(v,'ᾂ','ἂι');
 v := replace(v,'ᾃ','ἃι');
 v := replace(v,'ᾄ','ἄι');
 v := replace(v,'ᾅ','ἅι');
 v := replace(v,'ᾆ','ἆι');
 v := replace(v,'ᾇ','ἇι');
 v := replace(v,'ᾈ','ἀι');
 v := replace(v,'ᾉ','ἁι');
 v := replace(v,'ᾊ','ἂι');
 v := replace(v,'ᾋ','ἃι');
 v := replace(v,'ᾌ','ἄι');
 v := replace(v,'ᾍ','ἅι');
 v := replace(v,'ᾎ','ἆι');
 v := replace(v,'ᾏ','ἇι');
 v := replace(v,'ᾐ','ἠι');
 v := replace(v,'ᾑ','ἡι');
 v := replace(v,'ᾒ','ἢι');
 v := replace(v,'ᾓ','ἣι');
 v := replace(v,'ᾔ','ἤι');
 v := replace(v,'ᾕ','ἥι');
 v := replace(v,'ᾖ','ἦι');
 v := replace(v,'ᾗ','ἧι');
 v := replace(v,'ᾘ','ἠι');
 v := replace(v,'ᾙ','ἡι');
 v := replace(v,'ᾚ','ἢι');
 v := replace(v,'ᾛ','ἣι');
 v := replace(v,'ᾜ','ἤι');
 v := replace(v,'ᾝ','ἥι');
 v := replace(v,'ᾞ','ἦι');
 v := replace(v,'ᾟ','ἧι');
 v := replace(v,'ᾠ','ὠι');
 v := replace(v,'ᾡ','ὡι');
 v := replace(v,'ᾢ','ὢι');
 v := replace(v,'ᾣ','ὣι');
 v := replace(v,'ᾤ','ὤι');
 v := replace(v,'ᾥ','ὥι');
 v := replace(v,'ᾦ','ὦι');
 v := replace(v,'ᾧ','ὧι');
 v := replace(v,'ᾨ','ὠι');
 v := replace(v,'ᾩ','ὡι');
 v := replace(v,'ᾪ','ὢι');
 v := replace(v,'ᾫ','ὣι');
 v := replace(v,'ᾬ','ὤι');
 v := replace(v,'ᾭ','ὥι');
 v := replace(v,'ᾮ','ὦι');
 v := replace(v,'ᾯ','ὧι');
 v := replace(v,'ᾲ','ὰι');
 v := replace(v,'ᾳ','αι');
 v := replace(v,'ᾴ','άι');
 v := replace(v,'ᾶ','ᾶ');
 v := replace(v,'ᾷ','ᾶι');
 v := replace(v,'ᾼ','αι');
 v := replace(v,'ῂ','ὴι');
 v := replace(v,'ῃ','ηι');
 v := replace(v,'ῄ','ήι');
 v := replace(v,'ῆ','ῆ');
 v := replace(v,'ῇ','ῆι');
 v := replace(v,'ῌ','ηι');
 v := replace(v,'ῒ','ῒ');
 v := replace(v,'ΐ','ΐ');
 v := replace(v,'ῖ','ῖ');
 v := replace(v,'ῗ','ῗ');
 v := replace(v,'ῢ','ῢ');
 v := replace(v,'ΰ','ΰ');
 v := replace(v,'ῤ','ῤ');
 v := replace(v,'ῦ','ῦ');
 v := replace(v,'ῧ','ῧ');
 v := replace(v,'ῲ','ὼι');
 v := replace(v,'ῳ','ωι');
 v := replace(v,'ῴ','ώι');
 v := replace(v,'ῶ','ῶ');
 v := replace(v,'ῷ','ῶι');
 v := replace(v,'ῼ','ωι');
 v := replace(v,'ﬀ','ff');
 v := replace(v,'ﬁ','fi');
 v := replace(v,'ﬂ','fl');
 v := replace(v,'ﬃ','ffi');
 v := replace(v,'ﬄ','ffl');
 v := replace(v,'ﬅ','st');
 v := replace(v,'ﬆ','st');
 v := replace(v,'ﬓ','մն');
 v := replace(v,'ﬔ','մե');
 v := replace(v,'ﬕ','մի');
 v := replace(v,'ﬖ','վն');
 v := replace(v,'ﬗ','մխ');
 RETURN translate(v,'ABCDEFGHIJKLMNOPQRSTUVWXYZµÀÁÂÃÄÅÆÇÈÉÊËÌÍÎÏÐÑÒÓÔÕÖØÙÚÛÜÝÞĀĂĄĆĈĊČĎĐĒĔĖĘĚĜĞĠĢĤĦĨĪĬĮĲĴĶĹĻĽĿŁŃŅŇŊŌŎŐŒŔŖŘŚŜŞŠŢŤŦŨŪŬŮŰŲŴŶŸŹŻŽſƁƂƄƆƇƉƊƋƎƏƐƑƓƔƖƗƘƜƝƟƠƢƤƦƧƩƬƮƯƱƲƳƵƷƸƼǄǅǇǈǊǋǍǏǑǓǕǗǙǛǞǠǢǤǦǨǪǬǮǱǲǴǶǷǸǺǼǾȀȂȄȆȈȊȌȎȐȒȔȖȘȚȜȞȠȢȤȦȨȪȬȮȰȲȺȻȽȾɁɃɄɅɆɈɊɌɎͅͰͲͶͿΆΈΉΊΌΎΏΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩΪΫςϏϐϑϕϖϘϚϜϞϠϢϤϦϨϪϬϮϰϱϴϵϷϹϺϽϾϿЀЁЂЃЄЅІЇЈЉЊЋЌЍЎЏАБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯѠѢѤѦѨѪѬѮѰѲѴѶѸѺѼѾҀҊҌҎҐҒҔҖҘҚҜҞҠҢҤҦҨҪҬҮҰҲҴҶҸҺҼҾӀӁӃӅӇӉӋӍӐӒӔӖӘӚӜӞӠӢӤӦӨӪӬӮӰӲӴӶӸӺӼӾԀԂԄԆԈԊԌԎԐԒԔԖԘԚԜԞԠԢԤԦԨԪԬԮԱԲԳԴԵԶԷԸԹԺԻԼԽԾԿՀՁՂՃՄՅՆՇՈՉՊՋՌՍՎՏՐՑՒՓՔՕՖႠႡႢႣႤႥႦႧႨႩႪႫႬႭႮႯႰႱႲႳႴႵႶႷႸႹႺႻႼႽႾႿჀჁჂჃჄჅჇჍᏸᏹᏺᏻᏼᏽᲀᲁᲂᲃᲄᲅᲆᲇᲈᲉᲐᲑᲒᲓᲔᲕᲖᲗᲘᲙᲚᲛᲜᲝᲞᲟᲠᲡᲢᲣᲤᲥᲦᲧᲨᲩᲪᲫᲬᲭᲮᲯᲰᲱᲲᲳᲴᲵᲶᲷᲸᲹᲺᲽᲾᲿḀḂḄḆḈḊḌḎḐḒḔḖḘḚḜḞḠḢḤḦḨḪḬḮḰḲḴḶḸḺḼḾṀṂṄṆṈṊṌṎṐṒṔṖṘṚṜṞṠṢṤṦṨṪṬṮṰṲṴṶṸṺṼṾẀẂẄẆẈẊẌẎẐẒẔẛẠẢẤẦẨẪẬẮẰẲẴẶẸẺẼẾỀỂỄỆỈỊỌỎỐỒỔỖỘỚỜỞỠỢỤỦỨỪỬỮỰỲỴỶỸỺỼỾἈἉἊἋἌἍἎἏἘἙἚἛἜἝἨἩἪἫἬἭἮἯἸἹἺἻἼἽἾἿὈὉὊὋὌὍὙὛὝὟὨὩὪὫὬὭὮὯᾸᾹᾺΆιῈΈῊΉῘῙῚΊῨῩῪΎῬῸΌῺΏΩKÅℲⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫⅬⅭⅮⅯↃⒶⒷⒸⒹⒺⒻⒼⒽⒾⒿⓀⓁⓂⓃⓄⓅⓆⓇⓈⓉⓊⓋⓌⓍⓎⓏⰀⰁⰂⰃⰄⰅⰆⰇⰈⰉⰊⰋⰌⰍⰎⰏⰐⰑⰒⰓⰔⰕⰖⰗⰘⰙⰚⰛⰜⰝⰞⰟⰠⰡⰢⰣⰤⰥⰦⰧⰨⰩⰪⰫⰬⰭⰮⰯⱠⱢⱣⱤⱧⱩⱫⱭⱮⱯⱰⱲⱵⱾⱿⲀⲂⲄⲆⲈⲊⲌⲎⲐⲒⲔⲖⲘⲚⲜⲞⲠⲢⲤⲦⲨⲪⲬⲮⲰⲲⲴⲶⲸⲺⲼⲾⳀⳂⳄⳆⳈⳊⳌⳎⳐⳒⳔⳖⳘⳚⳜⳞⳠⳢⳫⳭⳲꙀꙂꙄꙆꙈꙊꙌꙎꙐꙒꙔꙖꙘꙚꙜꙞꙠꙢꙤꙦꙨꙪꙬꚀꚂꚄꚆꚈꚊꚌꚎꚐꚒꚔꚖꚘꚚꜢꜤꜦꜨꜪꜬꜮꜲꜴꜶꜸꜺꜼꜾꝀꝂꝄꝆꝈꝊꝌꝎꝐꝒꝔꝖꝘꝚꝜꝞꝠꝢꝤꝦꝨꝪꝬꝮꝹꝻꝽꝾꞀꞂꞄꞆꞋꞍꞐꞒꞖꞘꞚꞜꞞꞠꞢꞤꞦꞨꞪꞫꞬꞭꞮꞰꞱꞲꞳꞴꞶꞸꞺꞼꞾꟀꟂꟄꟅꟆꟇꟉꟋꟌꟐꟖꟘꟚꟜꟵꭰꭱꭲꭳꭴꭵꭶꭷꭸꭹꭺꭻꭼꭽꭾꭿꮀꮁꮂꮃꮄꮅꮆꮇꮈꮉꮊꮋꮌꮍꮎꮏꮐꮑꮒꮓꮔꮕꮖꮗꮘꮙꮚꮛꮜꮝꮞꮟꮠꮡꮢꮣꮤꮥꮦꮧꮨꮩꮪꮫꮬꮭꮮꮯꮰꮱꮲꮳꮴꮵꮶꮷꮸꮹꮺꮻꮼꮽꮾꮿＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ𐐀𐐁𐐂𐐃𐐄𐐅𐐆𐐇𐐈𐐉𐐊𐐋𐐌𐐍𐐎𐐏𐐐𐐑𐐒𐐓𐐔𐐕𐐖𐐗𐐘𐐙𐐚𐐛𐐜𐐝𐐞𐐟𐐠𐐡𐐢𐐣𐐤𐐥𐐦𐐧𐒰𐒱𐒲𐒳𐒴𐒵𐒶𐒷𐒸𐒹𐒺𐒻𐒼𐒽𐒾𐒿𐓀𐓁𐓂𐓃𐓄𐓅𐓆𐓇𐓈𐓉𐓊𐓋𐓌𐓍𐓎𐓏𐓐𐓑𐓒𐓓𐕰𐕱𐕲𐕳𐕴𐕵𐕶𐕷𐕸𐕹𐕺𐕼𐕽𐕾𐕿𐖀𐖁𐖂𐖃𐖄𐖅𐖆𐖇𐖈𐖉𐖊𐖌𐖍𐖎𐖏𐖐𐖑𐖒𐖔𐖕𐲀𐲁𐲂𐲃𐲄𐲅𐲆𐲇𐲈𐲉𐲊𐲋𐲌𐲍𐲎𐲏𐲐𐲑𐲒𐲓𐲔𐲕𐲖𐲗𐲘𐲙𐲚𐲛𐲜𐲝𐲞𐲟𐲠𐲡𐲢𐲣𐲤𐲥𐲦𐲧𐲨𐲩𐲪𐲫𐲬𐲭𐲮𐲯𐲰𐲱𐲲𐵐𐵑𐵒𐵓𐵔𐵕𐵖𐵗𐵘𐵙𐵚𐵛𐵜𐵝𐵞𐵟𐵠𐵡𐵢𐵣𐵤𐵥𑢠𑢡𑢢𑢣𑢤𑢥𑢦𑢧𑢨𑢩𑢪𑢫𑢬𑢭𑢮𑢯𑢰𑢱𑢲𑢳𑢴𑢵𑢶𑢷𑢸𑢹𑢺𑢻𑢼𑢽𑢾𑢿𖹀𖹁𖹂𖹃𖹄𖹅𖹆𖹇𖹈𖹉𖹊𖹋𖹌𖹍𖹎𖹏𖹐𖹑𖹒𖹓𖹔𖹕𖹖𖹗𖹘𖹙𖹚𖹛𖹜𖹝𖹞𖹟𞤀𞤁𞤂𞤃𞤄𞤅𞤆𞤇𞤈𞤉𞤊𞤋𞤌𞤍𞤎𞤏𞤐𞤑𞤒𞤓𞤔𞤕𞤖𞤗𞤘𞤙𞤚𞤛𞤜𞤝𞤞𞤟𞤠𞤡','abcdefghijklmnopqrstuvwxyzμàáâãäåæçèéêëìíîïðñòóôõöøùúûüýþāăąćĉċčďđēĕėęěĝğġģĥħĩīĭįĳĵķĺļľŀłńņňŋōŏőœŕŗřśŝşšţťŧũūŭůűųŵŷÿźżžsɓƃƅɔƈɖɗƌǝəɛƒɠɣɩɨƙɯɲɵơƣƥʀƨʃƭʈưʊʋƴƶʒƹƽǆǆǉǉǌǌǎǐǒǔǖǘǚǜǟǡǣǥǧǩǫǭǯǳǳǵƕƿǹǻǽǿȁȃȅȇȉȋȍȏȑȓȕȗșțȝȟƞȣȥȧȩȫȭȯȱȳⱥȼƚⱦɂƀʉʌɇɉɋɍɏιͱͳͷϳάέήίόύώαβγδεζηθικλμνξοπρστυφχψωϊϋσϗβθφπϙϛϝϟϡϣϥϧϩϫϭϯκρθεϸϲϻͻͼͽѐёђѓєѕіїјљњћќѝўџабвгдежзийклмнопрстуфхцчшщъыьэюяѡѣѥѧѩѫѭѯѱѳѵѷѹѻѽѿҁҋҍҏґғҕҗҙқҝҟҡңҥҧҩҫҭүұҳҵҷҹһҽҿӏӂӄӆӈӊӌӎӑӓӕӗәӛӝӟӡӣӥӧөӫӭӯӱӳӵӷӹӻӽӿԁԃԅԇԉԋԍԏԑԓԕԗԙԛԝԟԡԣԥԧԩԫԭԯաբգդեզէըթժիլխծկհձղճմյնշոչպջռսվտրցւփքօֆⴀⴁⴂⴃⴄⴅⴆⴇⴈⴉⴊⴋⴌⴍⴎⴏⴐⴑⴒⴓⴔⴕⴖⴗⴘⴙⴚⴛⴜⴝⴞⴟⴠⴡⴢⴣⴤⴥⴧⴭᏰᏱᏲᏳᏴᏵвдосттъѣꙋᲊაბგდევზთიკლმნოპჟრსტუფქღყშჩცძწჭხჯჰჱჲჳჴჵჶჷჸჹჺჽჾჿḁḃḅḇḉḋḍḏḑḓḕḗḙḛḝḟḡḣḥḧḩḫḭḯḱḳḵḷḹḻḽḿṁṃṅṇṉṋṍṏṑṓṕṗṙṛṝṟṡṣṥṧṩṫṭṯṱṳṵṷṹṻṽṿẁẃẅẇẉẋẍẏẑẓẕṡạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹỻỽỿἀἁἂἃἄἅἆἇἐἑἒἓἔἕἠἡἢἣἤἥἦἧἰἱἲἳἴἵἶἷὀὁὂὃὄὅὑὓὕὗὠὡὢὣὤὥὦὧᾰᾱὰάιὲέὴήῐῑὶίῠῡὺύῥὸόὼώωkåⅎⅰⅱⅲⅳⅴⅵⅶⅷⅸⅹⅺⅻⅼⅽⅾⅿↄⓐⓑⓒⓓⓔⓕⓖⓗⓘⓙⓚⓛⓜⓝⓞⓟⓠⓡⓢⓣⓤⓥⓦⓧⓨⓩⰰⰱⰲⰳⰴⰵⰶⰷⰸⰹⰺⰻⰼⰽⰾⰿⱀⱁⱂⱃⱄⱅⱆⱇⱈⱉⱊⱋⱌⱍⱎⱏⱐⱑⱒⱓⱔⱕⱖⱗⱘⱙⱚⱛⱜⱝⱞⱟⱡɫᵽɽⱨⱪⱬɑɱɐɒⱳⱶȿɀⲁⲃⲅⲇⲉⲋⲍⲏⲑⲓⲕⲗⲙⲛⲝⲟⲡⲣⲥⲧⲩⲫⲭⲯⲱⲳⲵⲷⲹⲻⲽⲿⳁⳃⳅⳇⳉⳋⳍⳏⳑⳓⳕⳗⳙⳛⳝⳟⳡⳣⳬⳮⳳꙁꙃꙅꙇꙉꙋꙍꙏꙑꙓꙕꙗꙙꙛꙝꙟꙡꙣꙥꙧꙩꙫꙭꚁꚃꚅꚇꚉꚋꚍꚏꚑꚓꚕꚗꚙꚛꜣꜥꜧꜩꜫꜭꜯꜳꜵꜷꜹꜻꜽꜿꝁꝃꝅꝇꝉꝋꝍꝏꝑꝓꝕꝗꝙꝛꝝꝟꝡꝣꝥꝧꝩꝫꝭꝯꝺꝼᵹꝿꞁꞃꞅꞇꞌɥꞑꞓꞗꞙꞛꞝꞟꞡꞣꞥꞧꞩɦɜɡɬɪʞʇʝꭓꞵꞷꞹꞻꞽꞿꟁꟃꞔʂᶎꟈꟊɤꟍꟑꟗꟙꟛƛꟶᎠᎡᎢᎣᎤᎥᎦᎧᎨᎩᎪᎫᎬᎭᎮᎯᎰᎱᎲᎳᎴᎵᎶᎷᎸᎹᎺᎻᎼᎽᎾᎿᏀᏁᏂᏃᏄᏅᏆᏇᏈᏉᏊᏋᏌᏍᏎᏏᏐᏑᏒᏓᏔᏕᏖᏗᏘᏙᏚᏛᏜᏝᏞᏟᏠᏡᏢᏣᏤᏥᏦᏧᏨᏩᏪᏫᏬᏭᏮᏯａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ𐐨𐐩𐐪𐐫𐐬𐐭𐐮𐐯𐐰𐐱𐐲𐐳𐐴𐐵𐐶𐐷𐐸𐐹𐐺𐐻𐐼𐐽𐐾𐐿𐑀𐑁𐑂𐑃𐑄𐑅𐑆𐑇𐑈𐑉𐑊𐑋𐑌𐑍𐑎𐑏𐓘𐓙𐓚𐓛𐓜𐓝𐓞𐓟𐓠𐓡𐓢𐓣𐓤𐓥𐓦𐓧𐓨𐓩𐓪𐓫𐓬𐓭𐓮𐓯𐓰𐓱𐓲𐓳𐓴𐓵𐓶𐓷𐓸𐓹𐓺𐓻𐖗𐖘𐖙𐖚𐖛𐖜𐖝𐖞𐖟𐖠𐖡𐖣𐖤𐖥𐖦𐖧𐖨𐖩𐖪𐖫𐖬𐖭𐖮𐖯𐖰𐖱𐖳𐖴𐖵𐖶𐖷𐖸𐖹𐖻𐖼𐳀𐳁𐳂𐳃𐳄𐳅𐳆𐳇𐳈𐳉𐳊𐳋𐳌𐳍𐳎𐳏𐳐𐳑𐳒𐳓𐳔𐳕𐳖𐳗𐳘𐳙𐳚𐳛𐳜𐳝𐳞𐳟𐳠𐳡𐳢𐳣𐳤𐳥𐳦𐳧𐳨𐳩𐳪𐳫𐳬𐳭𐳮𐳯𐳰𐳱𐳲𐵰𐵱𐵲𐵳𐵴𐵵𐵶𐵷𐵸𐵹𐵺𐵻𐵼𐵽𐵾𐵿𐶀𐶁𐶂𐶃𐶄𐶅𑣀𑣁𑣂𑣃𑣄𑣅𑣆𑣇𑣈𑣉𑣊𑣋𑣌𑣍𑣎𑣏𑣐𑣑𑣒𑣓𑣔𑣕𑣖𑣗𑣘𑣙𑣚𑣛𑣜𑣝𑣞𑣟𖹠𖹡𖹢𖹣𖹤𖹥𖹦𖹧𖹨𖹩𖹪𖹫𖹬𖹭𖹮𖹯𖹰𖹱𖹲𖹳𖹴𖹵𖹶𖹷𖹸𖹹𖹺𖹻𖹼𖹽𖹾𖹿𞤢𞤣𞤤𞤥𞤦𞤧𞤨𞤩𞤪𞤫𞤬𞤭𞤮𞤯𞤰𞤱𞤲𞤳𞤴𞤵𞤶𞤷𞤸𞤹𞤺𞤻𞤼𞤽𞤾𞤿𞥀𞥁𞥂𞥃'); END; $$;
CREATE OR REPLACE FUNCTION mucont_purchase_summary(
 snap json, line_id text, qty numeric, unit_price numeric, osnap json,
 order_number text, confirmed_at text, override_factory text
) RETURNS json LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE price numeric; order_no text; local_name text; factory text; mark text; mark_image text;
 created text; raw_seq text; sequence_no int := 0;
 deleted boolean := coalesce(json_typeof(snap->'source_product_deleted')='boolean' AND snap->>'source_product_deleted'='true',false);
BEGIN
 BEGIN price := nullif(mucont_first(snap,'["purchaseUnitPrice","purchase_unit_price","default_purchase_unit_price","purchasePrice","purchase_price"]'), '')::numeric;
 EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN price := NULL; END;
 IF price IS NULL OR price=0 THEN price := unit_price; END IF;
 order_no := coalesce(nullif(mucont_first(osnap,'["order_no","orderNo"]'),''), nullif(mucont_first(osnap->'ledger_defaults','["order_no","orderNo"]'),''),order_number,'');
 IF lower(order_no) LIKE 'po-draft-%' THEN order_no := ''; END IF;
 local_name := mucont_text(snap,'["factory","production_factory"]');
 IF mucont_edited(snap,'factory') THEN factory := local_name;
 ELSE factory := coalesce(nullif(mucont_trim(override_factory),''),nullif(local_name,''),''); END IF;
 mark := coalesce(nullif(mucont_text(snap,'["mark","shipping_mark","markText"]'),''),nullif(mucont_first(osnap,'["mark","mark_text","markText"]'),''),mucont_first(osnap->'ledger_defaults','["mark","mark_text","markText"]'));
 mark_image := coalesce(nullif(mucont_text(snap,'["mark_image_path","markImagePath","mark_image_url","markImageUrl"]'),''),nullif(mucont_first(osnap,'["mark_image_path","mark_image_url","markImagePath","markImageUrl"]'),''),mucont_first(osnap->'ledger_defaults','["mark_image_path","mark_image_url","markImagePath","markImageUrl"]'));
 created := coalesce(nullif(mucont_first(snap,'["created_at"]'),''),confirmed_at,'');
 raw_seq := coalesce(nullif(mucont_first(json_build_object(
 'sequence',coalesce(snap->'sequence',snap->'snapshot'->'sequence'),
 'seq',coalesce(snap->'seq',snap->'snapshot'->'seq'),
 'source_pi_sequence',coalesce(snap->'source_pi_sequence',snap->'snapshot'->'source_pi_sequence')),
 '["sequence","seq","source_pi_sequence"]'),''),mucont_first(snap,'["sourcePiSequence"]'));
 BEGIN sequence_no := coalesce(trunc(nullif(raw_seq,'')::numeric)::int,0); EXCEPTION WHEN invalid_text_representation OR numeric_value_out_of_range THEN sequence_no := 0; END;
 IF sequence_no<=0 THEN BEGIN sequence_no := coalesce(substring(snap->>'source_pi_line_key' FROM '^seq\|([0-9]+)\|')::int,0); EXCEPTION WHEN numeric_value_out_of_range THEN sequence_no:=0; END; END IF;
 IF sequence_no<=0 THEN BEGIN sequence_no := coalesce(substring(line_id FROM '-line-([0-9]+)$')::int,0); EXCEPTION WHEN numeric_value_out_of_range THEN sequence_no:=0; END; END IF;
 RETURN json_build_object('order_no',order_no,'line_created_at',created,'source_pi_sequence',sequence_no,
  'mark',mark,'mark_image_path',mark_image,'factory',factory,
  'purchase_total',round(qty*price,2)::text,'ready',factory<>'' AND price>0 AND NOT deleted,
  'missing',concat_ws(' ',CASE WHEN factory='' THEN '工厂' END,CASE WHEN price<=0 THEN '采购单价' END,CASE WHEN deleted THEN '来源产品已删除' END));
END; $$;
CREATE OR REPLACE FUNCTION mucont_purchase_display(
 snap json, line_id text, line_name text, item_no text, qty numeric, unit_price numeric,
 osnap json, order_number text, confirmed_at text,
 override_chinese text, product_chinese text, override_display text, override_factory text,
 override_chinese_spec text, override_spec text, product_raw json,
 customer_requirements json, general_requirements json
) RETURNS json LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE
 tracked boolean := json_typeof(snap->'__edited__')='array'; price numeric; local_name text;
 chinese_name text; english_name text; factory text; specification text; order_no text;
 mark text; mark_image text; req text; created text; sequence_no int := 0; raw_seq text;
 deleted boolean := json_typeof(snap->'source_product_deleted')='boolean' AND snap->>'source_product_deleted'='true'; product_name text; summary json;
BEGIN
 tracked := coalesce(tracked,false); deleted := coalesce(deleted,false);
 summary := mucont_purchase_summary(snap,line_id,qty,unit_price,osnap,order_number,confirmed_at,override_factory);
 english_name := coalesce(nullif(line_name,''),nullif(mucont_text(snap,'["product_name","english_name"]'),''),item_no,'');
 local_name := mucont_text(snap,'["chinese_name","chineseName","chn_name","product_chinese_name"]');
 chinese_name := coalesce(CASE WHEN upper(mucont_trim(override_chinese))='NULL' THEN NULL ELSE nullif(mucont_trim(override_chinese),'') END,CASE WHEN upper(mucont_trim(product_chinese))='NULL' THEN NULL ELSE nullif(mucont_trim(product_chinese),'') END,'');
 IF mucont_edited(snap,'chinese_product_name') THEN chinese_name := local_name;
 ELSIF NOT tracked AND local_name<>'' AND (chinese_name='' OR mucont_casefold(local_name) NOT IN (
  mucont_casefold(coalesce(mucont_trim(line_name),'')),mucont_casefold(mucont_text(snap,'["product_name","english_name"]')),mucont_casefold(coalesce(mucont_trim(override_display),''))))
 THEN chinese_name := local_name; END IF;
 product_name := coalesce(nullif(chinese_name,''),nullif(line_name,''),item_no,'');
 local_name := coalesce(nullif(mucont_text(snap,'["chinese_specification","chineseSpecification","chn_specification","CHNSpecification"]'),''),mucont_text(snap,'["display_specification","displaySpecification","specification"]'));
 specification := coalesce(CASE WHEN upper(mucont_trim(override_chinese_spec))='NULL' THEN NULL ELSE nullif(mucont_trim(override_chinese_spec),'') END,CASE WHEN upper(mucont_trim(override_spec))='NULL' THEN NULL ELSE nullif(mucont_trim(override_spec),'') END,nullif(mucont_first(product_raw,'["CHNSpecification","chinese_specification"]'),''),'');
 IF mucont_edited(snap,'specification') THEN specification := local_name;
 ELSIF specification='' AND NOT tracked THEN specification := local_name; END IF;
 IF mucont_edited(snap,'product_requirement') OR (NOT tracked AND snap::jsonb ? 'product_requirement_text') THEN
  SELECT coalesce(string_agg(mucont_trim(v),E'\n'),'') INTO req FROM regexp_split_to_table(coalesce(snap->>'product_requirement_text',''),U&'[\000a\000d\000b\000c\001c\001d\001e\0085\2028\2029]') v WHERE mucont_trim(v)<>'';
 ELSE req := coalesce(nullif(mucont_requirements(customer_requirements),''),mucont_requirements(general_requirements)); END IF;
 RETURN (summary::jsonb || jsonb_build_object(
  'english_product_name',english_name,'chinese_product_name',chinese_name,'product_name',product_name,
  'specification',specification,'color_detail',mucont_text(snap,'["color_detail","colorDetail","colors"]'),
  'product_requirement',req))::json;
END; $$;
CREATE OR REPLACE FUNCTION mucont_attachment_lines_json(doc json) RETURNS json
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT coalesce(json_agg(v),'[]'::json) FROM mucont_attachment_lines(doc) v; $$;
