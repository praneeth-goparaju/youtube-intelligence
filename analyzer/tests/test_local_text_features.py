"""Tests for local text feature extraction."""

import pytest

from analyzer.src.analyzers.local_text_features import deep_merge, extract_local_features


class TestExtractLocalFeatures:
    """Test the main extract_local_features function."""

    def test_telugu_only_title(self):
        title = "హైదరాబాదీ చికెన్ బిర్యానీ రెసిపీ"
        result = extract_local_features(title, "")

        assert result["structure"]["characterCount"] == len(title)
        assert result["structure"]["teluguCharacterCount"] > 0
        assert result["structure"]["englishCharacterCount"] == 0
        assert result["language"]["hasTeluguScript"] is True
        assert result["language"]["hasLatinScript"] is False
        assert result["language"]["teluguRatio"] == 1.0
        assert result["language"]["primaryLanguage"] == "telugu"

    def test_english_only_title(self):
        title = "Best Chicken Biryani Recipe Ever"
        result = extract_local_features(title, "")

        assert result["structure"]["englishCharacterCount"] > 0
        assert result["structure"]["teluguCharacterCount"] == 0
        assert result["language"]["hasTeluguScript"] is False
        assert result["language"]["hasLatinScript"] is True
        assert result["language"]["englishRatio"] == 1.0
        assert result["language"]["primaryLanguage"] == "english"

    def test_hindi_only_title(self):
        language = extract_local_features("घर पर बिरयानी कैसे बनाएं", "")["language"]
        assert language["languages"] == ["hindi"]
        assert language["primaryLanguage"] == "hindi"
        assert language["secondaryLanguage"] == "none"
        assert language["englishRatio"] == 0

    def test_hindi_dominates_mixed_title(self):
        language = extract_local_features("घर पर बिरयानी कैसे बनाएं Recipe", "")["language"]
        assert language["primaryLanguage"] == "hindi"
        assert language["secondaryLanguage"] == "english"
        assert 0 < language["englishRatio"] < 0.5

    def test_mixed_title(self):
        title = "చికెన్ బిర్యానీ Recipe | Best Hyderabadi Style"
        result = extract_local_features(title, "")

        assert result["structure"]["teluguCharacterCount"] > 0
        assert result["structure"]["englishCharacterCount"] > 0
        assert result["language"]["hasTeluguScript"] is True
        assert result["language"]["hasLatinScript"] is True
        assert 0 < result["language"]["teluguRatio"] < 1
        assert 0 < result["language"]["englishRatio"] < 1
        assert result["structure"]["separator"] == "|"
        assert result["structure"]["segmentCount"] == 2

    def test_title_with_emoji(self):
        title = "🔥 Best Biryani Recipe 😋"
        result = extract_local_features(title, "")

        assert result["formatting"]["hasEmoji"] is True
        assert "🔥" in result["formatting"]["emojiList"]
        assert "start" in result["formatting"]["emojiPositions"]

    def test_title_with_brackets(self):
        title = "Biryani Recipe [OFFICIAL] (Full Version)"
        result = extract_local_features(title, "")

        assert result["formatting"]["hasBrackets"] is True
        # Round brackets take precedence over square when both are present
        assert result["formatting"]["bracketType"] == "round"

    def test_title_with_number(self):
        title = "Top 10 Biryani Recipes of 2024"
        result = extract_local_features(title, "")

        assert result["hooks"]["hasNumber"] is True
        assert "10" in result["hooks"]["numbers"]
        assert "2024" in result["hooks"]["numbers"]
        assert result["formatting"]["hasYear"] is True
        assert result["formatting"]["year"] == "2024"

    def test_title_question(self):
        title = "Which Biryani is the Best?"
        result = extract_local_features(title, "")

        assert result["hooks"]["isQuestion"] is True
        assert result["formatting"]["hasQuestion"] is True
        assert result["formatting"]["punctuationType"] == "question"

    def test_title_exclamation(self):
        title = "AMAZING Biryani Recipe!"
        result = extract_local_features(title, "")

        assert result["formatting"]["hasExclamation"] is True
        assert result["formatting"]["endsWithPunctuation"] is True
        assert result["formatting"]["punctuationType"] == "exclamation"

    def test_title_all_caps(self):
        title = "BEST BIRYANI EVER"
        result = extract_local_features(title, "")

        assert result["formatting"]["allCaps"] is True
        assert result["formatting"]["capitalization"] == "all-caps"

    def test_title_with_hashtag(self):
        title = "Biryani Recipe #cooking #food"
        result = extract_local_features(title, "")

        assert result["formatting"]["hasHashtag"] is True
        assert "#cooking" in result["formatting"]["hashtags"]

    def test_empty_title(self):
        result = extract_local_features("", "")

        assert result["structure"]["characterCount"] == 0
        assert result["structure"]["wordCount"] == 0


class TestDescriptionFeatures:
    """Test description feature extraction."""

    def test_description_with_timestamps(self):
        desc = "0:00 Intro\n2:30 Ingredients\n5:00 Cooking\n10:00 Plating"
        result = extract_local_features("Title", desc)

        da = result["descriptionAnalysis"]
        assert da["timestamps"]["hasTimestamps"] is True
        assert da["timestamps"]["timestampCount"] == 4

    def test_description_with_hashtags(self):
        desc = "Great recipe!\n\nFollow me!\n\n#biryani #cooking #recipe"
        result = extract_local_features("Title", desc)

        da = result["descriptionAnalysis"]
        assert da["hashtags"]["count"] == 3
        assert da["hashtags"]["position"] == "end"

    def test_description_with_links(self):
        desc = (
            "Follow me on Instagram: https://instagram.com/chef\n"
            "Check out this product: https://amzn.to/abc123\n"
            "Watch my other video: https://youtube.com/watch?v=xyz\n"
            "Playlist: https://youtube.com/playlist?list=PL123\n"
            "My website: https://mysite.com\n"
        )
        result = extract_local_features("Title", desc)

        links = result["descriptionAnalysis"]["links"]
        assert links["hasSocialMediaLinks"] is True
        assert links["hasAffiliateLinks"] is True
        assert links["hasOtherVideoLinks"] is True
        assert links["hasPlaylistLinks"] is True
        assert links["hasWebsiteLink"] is True
        assert links["totalLinkCount"] == 5

    def test_description_with_ctas(self):
        desc = "Please subscribe to my channel! Like this video and comment below!"
        result = extract_local_features("Title", desc)

        ctas = result["descriptionAnalysis"]["ctas"]
        assert ctas["hasSubscribeCTA"] is True
        assert ctas["hasLikeCTA"] is True
        assert ctas["hasCommentCTA"] is True

    def test_description_monetization(self):
        desc = (
            "This video is sponsored by BrandX.\n"
            "Use code CHEF20 for 20% off.\n"
            "#ad #sponsored\n"
            "Support me on Patreon: https://patreon.com/chef\n"
            "Check out my merch store!\n"
        )
        result = extract_local_features("Title", desc)

        mon = result["descriptionAnalysis"]["monetization"]
        assert mon["hasSponsorMention"] is True
        assert mon["hasDisclosure"] is True
        assert mon["hasDiscountCode"] is True
        assert mon["hasMerchLink"] is True
        assert mon["hasDonationLink"] is True

    @pytest.mark.parametrize(
        "description",
        ["Use a large pot to cook the rice.", "I use fresh ingredients.", "There is a discount at the shop."],
    )
    def test_ordinary_instructions_are_not_discount_codes(self, description):
        assert (
            extract_local_features("Recipe", description)["descriptionAnalysis"]["monetization"]["hasDiscountCode"]
            is False
        )

    @pytest.mark.parametrize(
        "description",
        [
            "Use code CHEF20 for 20% off.",
            "Promo code: SAVE20",
            "Discount code SAVE20",
            "Coupon code: SAVE20",
            "Code: CHEF20",
        ],
    )
    def test_discount_code_phrases(self, description):
        assert (
            extract_local_features("Recipe", description)["descriptionAnalysis"]["monetization"]["hasDiscountCode"]
            is True
        )

    @pytest.mark.parametrize("name", ["Pin", "PIN-", "IFSC", "HSN", "Source", "Dress"])
    def test_codes_that_give_no_discount(self, name):
        description = f"Hyderabad, {name} code: 500081"
        for text, expected in ((description, False), (f"{description}\nUse my code: CHEF20", True)):
            monetization = extract_local_features("Recipe", text)["descriptionAnalysis"]["monetization"]
            assert monetization["hasDiscountCode"] is expected

    @pytest.mark.parametrize(("description", "expected"), [("New pan #ad #kitchen", True), ("My #adventure", False)])
    def test_the_ad_hashtag_is_a_sponsor_mention(self, description, expected):
        monetization = extract_local_features("Recipe", description)["descriptionAnalysis"]["monetization"]
        assert monetization["hasSponsorMention"] is expected

    def test_empty_description(self):
        result = extract_local_features("Title", "")

        da = result["descriptionAnalysis"]
        assert da["structure"]["length"] == 0
        assert da["structure"]["lineCount"] == 0
        assert da["timestamps"]["hasTimestamps"] is False
        assert da["links"]["totalLinkCount"] == 0
        assert da["monetization"]["hasSponsorMention"] is False


class TestDeepMerge:
    """Test the deep_merge utility."""

    def test_nested_merge(self):
        base = {"a": {"x": 1, "y": 2}, "b": 3}
        overlay = {"a": {"y": 99, "z": 100}}
        result = deep_merge(base, overlay)

        assert result == {"a": {"x": 1, "y": 99, "z": 100}, "b": 3}

    def test_does_not_mutate_inputs(self):
        base = {"a": {"x": 1}}
        overlay = {"a": {"y": 2}}
        result = deep_merge(base, overlay)

        assert base == {"a": {"x": 1}}
        assert overlay == {"a": {"y": 2}}
        assert result == {"a": {"x": 1, "y": 2}}

    def test_overlay_wins_for_non_dict(self):
        base = {"a": [1, 2, 3]}
        overlay = {"a": [4, 5]}
        result = deep_merge(base, overlay)

        assert result == {"a": [4, 5]}


class TestScripts:
    """Titles are not only Telugu, Hindi and English."""

    @pytest.mark.parametrize(
        ("title", "script", "language"),
        [
            ("சிக்கன் பிரியாணி செய்வது எப்படி", "tamil", "tamil"),
            ("ಚಿಕನ್ ಬಿರಿಯಾನಿ ಮಾಡುವ ವಿಧಾನ", "kannada", "kannada"),
            ("ചിക്കൻ ബിരിയാണി ഉണ്ടാക്കുന്ന വിധം", "malayalam", "malayalam"),
            ("চিকেন বিরিয়ানি রেসিপি", "bengali", "bengali"),
            ("ચિકન બિરયાની બનાવવાની રીત", "gujarati", "gujarati"),
            ("ਚਿਕਨ ਬਿਰਯਾਨੀ ਬਣਾਉਣ ਦਾ ਤਰੀਕਾ", "gurmukhi", "punjabi"),
            ("ଚିକେନ୍ ବିରିୟାନି", "odia", "odia"),
            ("Рецепт плова", "other", "other"),
        ],
    )
    def test_a_title_in_another_script_is_not_called_english(self, title, script, language):
        result = extract_local_features(title, "")

        assert result["language"]["scripts"] == [script]
        assert result["language"]["languages"] == [language]
        assert result["language"]["primaryLanguage"] == language
        assert result["language"]["secondaryLanguage"] == "none"
        assert result["language"]["englishRatio"] == 0
        assert result["formatting"]["hasSpecialChars"] is False
        assert result["formatting"]["hasEmoji"] is False

    @pytest.mark.parametrize("title", ["", "2024", "🔥🔥🔥"])
    def test_a_title_without_letters_has_no_language(self, title):
        language = extract_local_features(title, "")["language"]
        assert language["languages"] == ["none"]
        assert language["primaryLanguage"] == "none"
        assert language["scripts"] == []

    def test_the_language_with_most_letters_is_first(self):
        language = extract_local_features("சிக்கன் பிரியாணி செய்வது எப்படி Recipe", "")["language"]
        assert language["primaryLanguage"] == "tamil"
        assert language["secondaryLanguage"] == "english"

    @pytest.mark.parametrize("title", ["సాఫ్ట్\u200cవేర్ ఉద్యోగం", "क\u200dष और रसोई", "रसोई। भाग १"])
    def test_joiners_and_vowel_signs_are_no_symbols(self, title):
        formatting = extract_local_features(title, "")["formatting"]
        assert formatting["hasSpecialChars"] is False
        assert formatting["hasEmoji"] is False

    def test_a_joined_emoji_stays_one_emoji(self):
        formatting = extract_local_features("Dinner 👨‍👩‍👧 today", "")["formatting"]
        assert formatting["hasEmoji"] is True
        assert "👨‍👩‍👧" in formatting["emojiList"]
        assert formatting["hasSpecialChars"] is False

    def test_a_degree_sign_is_no_emoji(self):
        assert extract_local_features("Bake at 180°C", "")["formatting"]["hasEmoji"] is False

    def test_hashtags_keep_their_vowel_signs(self):
        formatting = extract_local_features("खाना #रेसिपी #தமிழ் #వంటలు।", "")["formatting"]
        assert formatting["hashtags"] == "#रेसिपी, #தமிழ், #వంటలు"


def monetization(description):
    return extract_local_features("Recipe", description)["descriptionAnalysis"]["monetization"]


def links(description):
    return extract_local_features("Recipe", description)["descriptionAnalysis"]["links"]


def ctas(description):
    return extract_local_features("Recipe", description)["descriptionAnalysis"]["ctas"]


class TestOrdinaryWords:
    """Words that also have a plain meaning in a recipe or in an address."""

    @pytest.mark.parametrize(
        "description",
        [
            "Store in the fridge for 3 days.",
            "Buy paneer at any Indian store near you.",
            "I found it in a small shop in Weimar.",
            "Dinner around the bonfire",
        ],
    )
    def test_storing_food_is_no_merch(self, description):
        assert monetization(description)["hasMerchLink"] is False

    @pytest.mark.parametrize(
        "description",
        [
            "Get the merch",
            "Our merchandise is back",
            "Visit my shop: https://example.com/shop",
            "Order the apron in our online store",
            "Shop: https://example.com",
            "https://shop.example.com",
            "https://kitchen.myshopify.com",
            "https://teespring.com/stores/kitchen",
            "https://www.bonfire.com/kitchen",
        ],
    )
    def test_merch_is_found(self, description):
        assert monetization(description)["hasMerchLink"] is True

    @pytest.mark.parametrize("domain", ["netflix.com", "dropbox.com", "wix.com", "fb.com.example.org", "notbit.ly"])
    def test_a_similar_address_is_only_a_website(self, domain):
        found = links(f"See https://{domain}/page")
        assert found["hasWebsiteLink"] is True
        assert found["hasSocialMediaLinks"] is False
        assert found["hasAffiliateLinks"] is False

    @pytest.mark.parametrize(
        "address", ["x.com/chef", "www.instagram.com/chef", "m.facebook.com/chef", "X.com:443/chef"]
    )
    def test_social_links_are_found(self, address):
        assert links(f"https://{address}")["hasSocialMediaLinks"] is True

    @pytest.mark.parametrize(
        "description",
        [
            "Goes well with dishes like biryani.",
            "I would like to thank you.",
            "Cook it as long as you like.",
            "Vegetables like karela",
            "Toppings like cheese, or desserts like pannacotta",
            "We are a like-minded group",
        ],
    )
    def test_comparing_dishes_is_no_call_to_like(self, description):
        assert ctas(description)["hasLikeCTA"] is False

    @pytest.mark.parametrize(
        "description",
        [
            "Like this video and comment below",
            "If you liked the video, tell me",
            "Like and subscribe!",
            "LIKE | SHARE | SUBSCRIBE",
            "Subscribe, like and comment",
            "Please like",
            "Don't forget to like",
            "Hit the like button",
            "Give it a like",
            "Video ko like karein",
            "Like cheyandi",
            "👍 if you try it",
        ],
    )
    def test_calls_to_like_are_found(self, description):
        assert ctas(description)["hasLikeCTA"] is True

    def test_a_sandwich_is_no_call_to_subscribe(self):
        assert ctas("Meatball sub with cheese")["hasSubscribeCTA"] is False
        assert ctas("Sub to the channel")["hasSubscribeCTA"] is True
