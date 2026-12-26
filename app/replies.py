"""Every message the customer can receive, in English, Hinglish, Hindi and Tamil.

Replies are fixed templates on purpose (brief requirement M6): the AI model
never writes customer-facing text, so it can't promise refunds, discounts or
free delivery. guard() is a second safety net on every outgoing message.
Ask a native speaker to check the Hindi and Tamil lines before go-live.
"""
import re

T = {
    "greet_CUSTOMER_NOT_REACHABLE": {
        "en": "Hi {name}, this is Dellivery. We tried to deliver your order but couldn't reach you. When should we come again? Pick a day (today to 3 days ahead, not Sunday) and morning, afternoon or evening.",
        "hinglish": "Hi {name}, Dellivery se message hai. Aapka order deliver karne aaye the par aapse baat nahi ho payi. Dobara kab aayein? Din batayein (aaj se 3 din tak, Sunday nahi) aur subah, dopahar ya shaam.",
        "hi": "नमस्ते {name}, यह Dellivery है। हम आपका ऑर्डर देने आए थे पर आपसे संपर्क नहीं हो पाया। हम दोबारा कब आएँ? दिन बताइए (आज से 3 दिन तक, रविवार नहीं) और सुबह, दोपहर या शाम।",
        "ta": "வணக்கம் {name}, இது Dellivery. உங்கள் ஆர்டரை டெலிவரி செய்ய வந்தோம், ஆனால் உங்களைத் தொடர்பு கொள்ள முடியவில்லை. மீண்டும் எப்போது வரலாம்? நாள் (இன்று முதல் 3 நாட்களுக்குள், ஞாயிறு தவிர) மற்றும் காலை, மதியம் அல்லது மாலை சொல்லுங்கள்.",
    },
    "greet_FUTURE_DELIVERY_REQUESTED": {
        "en": "Hi {name}, this is Dellivery. You asked for a later delivery. Which day (up to 3 days ahead, not Sunday) and time (morning, afternoon or evening) suits you?",
        "hinglish": "Hi {name}, Dellivery se message hai. Aapne baad mein delivery maangi thi. Kaunsa din (3 din tak, Sunday nahi) aur time (subah, dopahar ya shaam) theek rahega?",
        "hi": "नमस्ते {name}, यह Dellivery है। आपने बाद में डिलीवरी माँगी थी। कौन सा दिन (3 दिन तक, रविवार नहीं) और समय (सुबह, दोपहर या शाम) ठीक रहेगा?",
        "ta": "வணக்கம் {name}, இது Dellivery. பின்னர் டெலிவரி கேட்டிருந்தீர்கள். எந்த நாள் (3 நாட்களுக்குள், ஞாயிறு தவிர), எந்த நேரம் (காலை, மதியம் அல்லது மாலை) வசதி?",
    },
    "greet_ADDRESS_ISSUE": {
        "en": "Hi {name}, this is Dellivery. Our rider couldn't find your address. Please send the house number and street, a landmark, and the 6-digit pincode.",
        "hinglish": "Hi {name}, Dellivery se message hai. Rider ko aapka address nahi mila. House number aur gali, koi landmark, aur 6 digit pincode bhej dijiye.",
        "hi": "नमस्ते {name}, यह Dellivery है। हमारे राइडर को आपका पता नहीं मिला। कृपया मकान नंबर और गली, कोई लैंडमार्क और 6 अंकों का पिनकोड भेजिए।",
        "ta": "வணக்கம் {name}, இது Dellivery. எங்கள் டெலிவரி நபருக்கு உங்கள் முகவரி கிடைக்கவில்லை. வீட்டு எண் மற்றும் தெரு, அருகிலுள்ள அடையாளம், 6 இலக்க பின்கோடு அனுப்புங்கள்.",
    },
    "greet_CUSTOMER_REFUSED": {
        "en": "Hi {name}, this is Dellivery. Your order was refused at the door. Would you like a new delivery time, or should we return it to the seller?",
        "hinglish": "Hi {name}, Dellivery se message hai. Aapka order door par mana kar diya gaya. Kya naya delivery time chahiye, ya order seller ko wapas bhej dein?",
        "hi": "नमस्ते {name}, यह Dellivery है। आपका ऑर्डर दरवाज़े पर लौटा दिया गया। क्या आप नया डिलीवरी समय चाहते हैं, या ऑर्डर विक्रेता को वापस भेज दें?",
        "ta": "வணக்கம் {name}, இது Dellivery. உங்கள் ஆர்டர் வாசலில் மறுக்கப்பட்டது. புதிய டெலிவரி நேரம் வேண்டுமா, அல்லது விற்பனையாளரிடம் திருப்பி அனுப்பலாமா?",
    },
    "greet_COD_NOT_READY": {
        "en": "Hi {name}, this is Dellivery. Cash wasn't ready when we came. We can come again at a time that suits you, or switch to online payment and the TMS will send you a payment link. Which do you prefer?",
        "hinglish": "Hi {name}, Dellivery se message hai. Delivery ke time cash ready nahi tha. Hum aapke time par dobara aa sakte hain, ya online payment par switch kar sakte hain, payment link aapko mil jayega. Kya theek rahega?",
        "hi": "नमस्ते {name}, यह Dellivery है। डिलीवरी के समय नकद तैयार नहीं था। हम आपके समय पर दोबारा आ सकते हैं, या ऑनलाइन भुगतान पर बदल सकते हैं, भुगतान लिंक आपको मिल जाएगा। क्या ठीक रहेगा?",
        "ta": "வணக்கம் {name}, இது Dellivery. டெலிவரி நேரத்தில் பணம் தயாராக இல்லை. உங்களுக்கு வசதியான நேரத்தில் மீண்டும் வரலாம், அல்லது ஆன்லைன் கட்டணத்திற்கு மாற்றலாம், கட்டண இணைப்பு உங்களுக்கு வரும். எது வசதி?",
    },
    "greet_default": {
        "en": "Hi {name}, this is Dellivery. Your delivery couldn't be completed. When should we come again (morning, afternoon or evening, up to 3 days ahead)?",
        "hinglish": "Hi {name}, Dellivery se message hai. Aapki delivery nahi ho payi. Dobara kab aayein (subah, dopahar ya shaam, 3 din tak)?",
        "hi": "नमस्ते {name}, यह Dellivery है। आपकी डिलीवरी पूरी नहीं हो पाई। हम दोबारा कब आएँ (सुबह, दोपहर या शाम, 3 दिन तक)?",
        "ta": "வணக்கம் {name}, இது Dellivery. உங்கள் டெலிவரி முடியவில்லை. மீண்டும் எப்போது வரலாம் (காலை, மதியம் அல்லது மாலை, 3 நாட்களுக்குள்)?",
    },
    "confirm_reattempt": {
        "en": "We'll deliver on {date} in the {slot}. Reply YES to confirm.",
        "hinglish": "Hum {date} ko {slot} mein deliver karenge. Confirm karne ke liye HAAN likhiye.",
        "hi": "हम {date} को {slot_hi} में डिलीवरी करेंगे। पक्का करने के लिए हाँ लिखिए।",
        "ta": "{date} அன்று {slot_ta} டெலிவரி செய்வோம். உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள்.",
    },
    "confirm_address": {
        "en": "We'll update your address to: {line1}, landmark {landmark}, {city_part}pincode {pincode}. Reply YES to confirm.",
        "hinglish": "Aapka address yeh kar denge: {line1}, landmark {landmark}, {city_part}pincode {pincode}. Confirm karne ke liye HAAN likhiye.",
        "hi": "आपका पता यह कर देंगे: {line1}, लैंडमार्क {landmark}, {city_part}पिनकोड {pincode}। पक्का करने के लिए हाँ लिखिए।",
        "ta": "உங்கள் முகவரியை இப்படி மாற்றுவோம்: {line1}, அடையாளம் {landmark}, {city_part}பின்கோடு {pincode}. உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள்.",
    },
    "ask_house": {
        "en": "Please send your house or flat number and street name.",
        "hinglish": "Apna house ya flat number aur gali ka naam bhej dijiye.",
        "hi": "कृपया अपना मकान या फ़्लैट नंबर और गली का नाम भेजिए।",
        "ta": "உங்கள் வீடு அல்லது பிளாட் எண் மற்றும் தெருவின் பெயரை அனுப்புங்கள்.",
    },
    "ask_landmark": {
        "en": "Thanks. Is there a landmark near your home, like a shop, temple or ATM? It helps the rider find you.",
        "hinglish": "Shukriya. Ghar ke paas koi landmark hai, jaise dukaan, mandir ya ATM? Isse rider aapko aasani se dhoondh lega.",
        "hi": "धन्यवाद। आपके घर के पास कोई लैंडमार्क है, जैसे दुकान, मंदिर या ATM? इससे राइडर आपको आसानी से ढूँढ लेगा।",
        "ta": "நன்றி. உங்கள் வீட்டின் அருகில் கடை, கோவில் அல்லது ATM போன்ற அடையாளம் ஏதாவது உள்ளதா? இது டெலிவரி நபர் உங்களைக் கண்டுபிடிக்க உதவும்.",
    },
    "pincode_not_served": {
        "en": "Sorry, we don't deliver to pincode {pincode}, or it may be mistyped. Please check and send the correct 6-digit pincode.",
        "hinglish": "Maaf kijiye, pincode {pincode} par hum deliver nahi karte, ya shayad galat type hua hai. Sahi 6 digit pincode bhej dijiye.",
        "hi": "माफ़ कीजिए, पिनकोड {pincode} पर हम डिलीवरी नहीं करते, या शायद यह गलत लिखा गया है। कृपया सही 6 अंकों का पिनकोड भेजिए।",
        "ta": "மன்னிக்கவும், பின்கோடு {pincode} பகுதிக்கு நாங்கள் டெலிவரி செய்வதில்லை, அல்லது தவறாக எழுதப்பட்டிருக்கலாம். சரியான 6 இலக்க பின்கோடை அனுப்புங்கள்.",
    },
    "write_failed": {
        "en": "Thank you. We couldn't save this in our system just now, so a member of our team will finish it and contact you.",
        "hinglish": "Shukriya. Abhi hum ise system mein save nahi kar paaye, isliye hamari team ise poora karke aapse sampark karegi.",
        "hi": "धन्यवाद। अभी हम इसे सिस्टम में सेव नहीं कर पाए, इसलिए हमारी टीम इसे पूरा करके आपसे संपर्क करेगी।",
        "ta": "நன்றி. இப்போது இதை எங்கள் அமைப்பில் சேமிக்க முடியவில்லை, எனவே எங்கள் குழு இதை முடித்து உங்களைத் தொடர்பு கொள்ளும்.",
    },
    "no_prepaid": {
        "en": "Sorry, {brand} doesn't offer online payment for this order. We can deliver again at a time that suits you. When should we come?",
        "hinglish": "Maaf kijiye, {brand} is order par online payment nahi deta. Hum aapke time par dobara deliver kar sakte hain. Kab aayein?",
        "hi": "माफ़ कीजिए, {brand} इस ऑर्डर पर ऑनलाइन भुगतान की सुविधा नहीं देता। हम आपके समय पर दोबारा डिलीवरी कर सकते हैं। कब आएँ?",
        "ta": "மன்னிக்கவும், {brand} இந்த ஆர்டருக்கு ஆன்லைன் கட்டண வசதி தரவில்லை. உங்களுக்கு வசதியான நேரத்தில் மீண்டும் டெலிவரி செய்யலாம். எப்போது வரலாம்?",
    },
    "already_done": {
        "en": "Your delivery is already updated. Thank you.",
        "hinglish": "Aapki delivery pehle hi update ho chuki hai. Dhanyavaad.",
        "hi": "आपकी डिलीवरी पहले ही अपडेट हो चुकी है। धन्यवाद।",
        "ta": "உங்கள் டெலிவரி ஏற்கனவே புதுப்பிக்கப்பட்டுள்ளது. நன்றி.",
    },
    "confirm_prepaid": {
        "en": "We'll switch this order to online payment and you'll get a payment link. Reply YES to confirm.",
        "hinglish": "Hum is order ko online payment par switch kar denge aur aapko payment link milega. Confirm karne ke liye HAAN likhiye.",
        "hi": "हम इस ऑर्डर को ऑनलाइन भुगतान पर बदल देंगे और आपको भुगतान लिंक मिलेगा। पक्का करने के लिए हाँ लिखिए।",
        "ta": "இந்த ஆர்டரை ஆன்லைன் கட்டணத்திற்கு மாற்றுவோம், உங்களுக்கு கட்டண இணைப்பு வரும். உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள்.",
    },
    "confirm_rto": {
        "en": "Understood. Should we return this order to the seller? Reply YES to confirm.",
        "hinglish": "Theek hai. Kya yeh order seller ko wapas bhej dein? Confirm karne ke liye HAAN likhiye.",
        "hi": "ठीक है। क्या यह ऑर्डर विक्रेता को वापस भेज दें? पक्का करने के लिए हाँ लिखिए।",
        "ta": "சரி. இந்த ஆர்டரை விற்பனையாளரிடம் திருப்பி அனுப்பலாமா? உறுதி செய்ய ஆம் என்று பதில் அனுப்புங்கள்.",
    },
    "done": {
        "en": "Done, thank you. We've updated your delivery.",
        "hinglish": "Ho gaya, dhanyavaad. Aapki delivery update kar di hai.",
        "hi": "हो गया, धन्यवाद। आपकी डिलीवरी अपडेट कर दी गई है।",
        "ta": "முடிந்தது, நன்றி. உங்கள் டெலிவரியை புதுப்பித்துவிட்டோம்.",
    },
    "try_again": {
        "en": "No problem. Please tell us the correct details again.",
        "hinglish": "Koi baat nahi. Sahi details phir se bata dijiye.",
        "hi": "कोई बात नहीं। कृपया सही जानकारी फिर से बताइए।",
        "ta": "பரவாயில்லை. சரியான விவரங்களை மீண்டும் சொல்லுங்கள்.",
    },
    "ask_pincode": {
        "en": "Please send the full address with a valid 6-digit pincode.",
        "hinglish": "Poora address sahi 6 digit pincode ke saath bhej dijiye.",
        "hi": "कृपया पूरा पता सही 6 अंकों के पिनकोड के साथ भेजिए।",
        "ta": "சரியான 6 இலக்க பின்கோடுடன் முழு முகவரியை அனுப்புங்கள்.",
    },
    "ask_day": {
        "en": "Which day works: today, tomorrow or the day after?",
        "hinglish": "Kaunsa din theek hai: aaj, kal ya parso?",
        "hi": "कौन सा दिन ठीक है: आज, कल या परसों?",
        "ta": "எந்த நாள் வசதி: இன்று, நாளை அல்லது நாளை மறுநாள்?",
    },
    "day_out_of_range": {
        "en": "We can deliver today or in the next 3 days, but not on Sunday. Which day works: today, tomorrow or the day after?",
        "hinglish": "Hum aaj se agle 3 din tak deliver kar sakte hain, Sunday ko nahi. Kaunsa din theek hai: aaj, kal ya parso?",
        "hi": "हम आज से अगले 3 दिन तक डिलीवरी कर सकते हैं, रविवार को नहीं। कौन सा दिन ठीक है: आज, कल या परसों?",
        "ta": "இன்று முதல் அடுத்த 3 நாட்களுக்குள் டெலிவரி செய்ய முடியும், ஞாயிறு அன்று இல்லை. எந்த நாள் வசதி: இன்று, நாளை அல்லது நாளை மறுநாள்?",
    },
    "ask_slot": {
        "en": "Morning, afternoon or evening?",
        "hinglish": "Subah, dopahar ya shaam?",
        "hi": "सुबह, दोपहर या शाम?",
        "ta": "காலை, மதியம் அல்லது மாலை?",
    },
    "no_promise": {
        "en": "Sorry, we can't offer discounts or refunds. We can deliver again at a time that suits you, or return the order. Which would you like?",
        "hinglish": "Maaf kijiye, hum discount ya refund nahi de sakte. Hum aapke time par dobara deliver kar sakte hain, ya order wapas bhej sakte hain. Kya chahiye?",
        "hi": "माफ़ कीजिए, हम छूट या रिफंड नहीं दे सकते। हम आपके समय पर दोबारा डिलीवरी कर सकते हैं, या ऑर्डर वापस भेज सकते हैं। आप क्या चाहेंगे?",
        "ta": "மன்னிக்கவும், தள்ளுபடி அல்லது பணத்தைத் திருப்பித் தர முடியாது. உங்களுக்கு வசதியான நேரத்தில் மீண்டும் டெலிவரி செய்யலாம், அல்லது ஆர்டரைத் திருப்பி அனுப்பலாம். எது வேண்டும்?",
    },
    "redirect": {
        "en": "I can only help with your Dellivery order. When should we deliver it?",
        "hinglish": "Main sirf aapke Dellivery order mein madad kar sakta hoon. Delivery kab karein?",
        "hi": "मैं सिर्फ़ आपके Dellivery ऑर्डर में मदद कर सकता हूँ। डिलीवरी कब करें?",
        "ta": "உங்கள் Dellivery ஆர்டருக்கு மட்டுமே உதவ முடியும். எப்போது டெலிவரி செய்யலாம்?",
    },
    "close_politely": {
        "en": "Sorry for the trouble. A member of our support team will contact you. Thank you.",
        "hinglish": "Pareshani ke liye maaf kijiye. Hamari support team aapse sampark karegi. Dhanyavaad.",
        "hi": "परेशानी के लिए माफ़ कीजिए। हमारी सहायता टीम आपसे संपर्क करेगी। धन्यवाद।",
        "ta": "சிரமத்திற்கு மன்னிக்கவும். எங்கள் உதவிக் குழு உங்களைத் தொடர்பு கொள்ளும். நன்றி.",
    },
    "opted_out": {
        "en": "You won't get more messages from us. Thank you.",
        "hinglish": "Aapko ab humse aur message nahi aayenge. Dhanyavaad.",
        "hi": "अब आपको हमारी ओर से और संदेश नहीं आएँगे। धन्यवाद।",
        "ta": "இனி எங்களிடமிருந்து செய்திகள் வராது. நன்றி.",
    },
    "reminder": {
        "en": "Reminder from Dellivery: please reply so we can deliver your order. Reply STOP to stop messages.",
        "hinglish": "Dellivery se yaad dilana: order deliver karne ke liye reply kar dijiye. Message band karne ke liye STOP likhiye.",
        "hi": "Dellivery की ओर से याद दिलाना: ऑर्डर पहुँचाने के लिए कृपया जवाब दीजिए। संदेश बंद करने के लिए STOP लिखिए।",
        "ta": "Dellivery நினைவூட்டல்: உங்கள் ஆர்டரை டெலிவரி செய்ய பதில் அனுப்புங்கள். செய்திகளை நிறுத்த STOP என்று அனுப்புங்கள்.",
    },
    "not_understood": {
        "en": "Sorry, I didn't get that. Please tell us a day and time for delivery, or send your full address with pincode.",
        "hinglish": "Maaf kijiye, samajh nahi aaya. Delivery ka din aur time batayein, ya pincode ke saath poora address bhejiye.",
        "hi": "माफ़ कीजिए, समझ नहीं आया। डिलीवरी का दिन और समय बताइए, या पिनकोड के साथ पूरा पता भेजिए।",
        "ta": "மன்னிக்கவும், புரியவில்லை. டெலிவரி நாள் மற்றும் நேரம் சொல்லுங்கள், அல்லது பின்கோடுடன் முழு முகவரியை அனுப்புங்கள்.",
    },
}

SLOT_HI = {"morning": "सुबह", "afternoon": "दोपहर", "evening": "शाम"}
SLOT_TA = {"morning": "காலை", "afternoon": "மதியம்", "evening": "மாலை"}
SLOT_HINGLISH = {"morning": "subah", "afternoon": "dopahar", "evening": "shaam"}

# Words a reply must never contain (M6). Checked on every outgoing message.
FORBIDDEN = re.compile(r"(\d+\s*%|free delivery|we will refund|we'll refund|you will get a refund|"
                       r"discount (of|given|applied)|cashback)", re.I)


def guard(text: str) -> str:
    """Last check before a message leaves. Blocks any promise of money off."""
    if FORBIDDEN.search(text):
        return T["no_promise"]["en"]
    return text


def say(key: str, lang: str, **fields) -> str:
    lang = lang if lang in ("en", "hinglish", "hi", "ta") else "en"
    options = T.get(key) or T["greet_default"]
    slot = fields.get("slot", "")
    fields.setdefault("name", "")
    fields.update(slot_hi=SLOT_HI.get(slot, slot), slot_ta=SLOT_TA.get(slot, slot))
    if lang == "hinglish":
        fields["slot"] = SLOT_HINGLISH.get(slot, slot)
    fields.setdefault("landmark", "-")
    fields["landmark"] = fields["landmark"] or "-"
    text = options[lang].format_map(_Missing(fields))
    return guard(re.sub(r"\s{2,}", " ", text.replace(" ,", ",")))


class _Missing(dict):
    def __missing__(self, key):
        return ""
