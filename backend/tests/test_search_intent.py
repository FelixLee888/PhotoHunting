from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.session import Base
from app.models import MediaItem
from app.schemas.search import SearchRequest
from app.services.search import SearchService
from app.services.search_intent import SearchContext, _interpret, location_filters, resolve_search, rule_intent


@pytest.fixture
def search():
    engine = create_engine('sqlite:///:memory:')
    Base.metadata.create_all(engine)
    service = SearchService.__new__(SearchService)
    service.settings = SimpleNamespace()
    service.embedder = Mock()
    service.vector_store = Mock()
    with Session(engine) as db:
        yield service, db
    engine.dispose()


def add(db, key, caption, country, year=2024):
    db.add(MediaItem(id=key, filename=key+'.jpg', source_path='/photos/'+key+'.jpg',
        checksum=key, media_type='image', caption=caption, country=country,
        date_taken=datetime(year, 1, 1)))


def test_cat_and_country_are_required_not_substrings(search):
    service, db = search
    add(db,'cuban-cat','Two kittens on a chair','Cuba')
    add(db,'wrong-place','A cat','Peru')
    add(db,'wrong-subject','A cathedral','Cuba')
    add(db,'cathedral-place','A building','Cuba')
    db.flush()
    db.get(MediaItem,'cathedral-place').city = 'Cat Town'
    db.commit()
    result=service.search(db,SearchRequest(query='show me cat photos in Cuba',sort='newest'))
    assert [x.id for x in result.results] == ['cuban-cat']
    assert result.search_context.subject_query == 'cat'
    assert result.interpretation == 'Photos · cat · Cuba'


def test_continent_and_activity_match_together(search):
    service, db = search
    add(db,'asia-dive','Scuba divers underwater','Thailand')
    add(db,'asia-cat','A cat in a shop','Thailand')
    add(db,'cuba-dive','Scuba diving','Cuba')
    add(db,'hong-kong','A diver in the sea','Hong Kong')
    db.commit()
    result=service.search(db,SearchRequest(query='show me diving photos in Asia',sort='newest'))
    assert {x.id for x in result.results} == {'asia-dive','hong-kong'}


def test_follow_up_preserves_subject_location_and_applies_year(search):
    service, db = search
    add(db,'recent','A cat','Cuba',2024);add(db,'old','A cat','Cuba',2023)
    db.commit()
    context=SearchContext(subject_query='cat',location='Cuba',media_type='image')
    result=service.search(db,SearchRequest(query='only 2024',search_context=context,sort='newest'))
    assert [x.id for x in result.results] == ['recent']
    assert result.search_context.location == 'Cuba'
    changed=rule_intent('what about dogs',context,date(2026,12,20))
    assert changed.subject_query == 'dogs' and changed.location == 'Cuba'
    fresh=rule_intent('show me diving photos in Asia',context,date(2026,12,20))
    assert fresh.subject_query == 'diving' and fresh.location == 'Asia'


def test_bare_black_cat_requires_color_bound_to_cat_not_substrings(search):
    service, db = search
    add(db, 'black-cat', 'A black cat sitting on a chair', 'Cuba', 2024)
    add(db, 'cat-is-black', 'A woman is petting a cat. The cat is black.', 'Cuba', 2024)
    add(db, 'one-of-black', 'Two cats sit on a wall. One of the cats is black.', 'Cuba', 2024)
    add(db, 'white-cat', 'A white cat sits on a black table', 'Cuba', 2024)
    add(db, 'black-nose', 'The cat is light brown. The nose of the cat is black.', 'Cuba', 2024)
    add(db, 'black-hat', 'The cat is white and orange. The hat on the cat is black and gold.', 'Cuba', 2024)
    add(db, 'black-eyes', 'The cat is white. The eyes of the cat are black.', 'Cuba', 2024)
    add(db, 'black-floor', 'The cat is white. The floor under the cat is black.', 'Cuba', 2024)
    add(db, 'black-object', 'The cat is white. There is a black object next to the cat.', 'Cuba', 2024)
    add(db, 'black-tripe', 'The cat is gray and black striped.', 'Cuba', 2024)
    add(db, 'mixed-color', 'A black and white cat is sitting on a chair. The cat is a black cat.', 'Cuba', 2024)
    add(db, 'sign', 'A fluffy light-colored cat sits below a sign with a black cat silhouette.', 'Cuba', 2024)
    add(db, 'shirt', 'A girl wears a pink shirt with a black cat on it.', 'Cuba', 2024)
    add(db, 'figurine', 'A black cat figurine sits on a wooden table.', 'Cuba', 2024)
    add(db, 'substring', 'A green turtle underwater. A person is truncated near a black shirt.', 'Maldives', 2024)
    db.commit()
    result = service.search(db, SearchRequest(query='black cat', sort='newest'))
    assert {item.id for item in result.results} == {'black-cat', 'cat-is-black', 'one-of-black'}
    assert result.total_count == 3


def test_keyword_word_boundary_does_not_match_substrings(search):
    service, db = search
    add(db, 'substring', 'A green turtle underwater. A person is truncated near a black shirt.', 'Maldives', 2024)
    add(db, 'whole-word', 'A cat sleeping on a wall.', 'Maldives', 2024)
    db.commit()
    result = service.search(db, SearchRequest(query='cat', sort='newest'))
    assert [item.id for item in result.results] == ['whole-word']
    assert result.total_count == 1


def test_place_prefixed_subject_and_year_trigger_llm_interpretation(search):
    service, db = search
    service.settings.search_intent_endpoint = 'http://127.0.0.1:8001/interpret'
    service.embedder.embed_query.return_value = None
    add(db, 'match', 'A bowl of Japanese ramen food', 'Japan', 2018)
    db.get(MediaItem, 'match').date_taken = datetime(2018, 9, 11)
    add(db, 'wrong-year', 'A bowl of ramen food', 'Japan', 2017)
    add(db, 'wrong-place', 'A bowl of ramen food', 'Peru', 2018)
    add(db, 'wrong-subject', 'A temple and garden', 'Japan', 2018)
    db.get(MediaItem, 'wrong-subject').date_taken = datetime(2018, 9, 12)
    db.commit()
    _interpret.cache_clear()
    response = Mock()
    response.json.return_value = {
        'output': '{"subject_query":"Japan food","location":"Japan","media_type":"image",'
                  '"date_from":"2018-01-01","date_to":"2018-12-31"}'
    }
    with patch('app.services.search_intent.httpx.post', return_value=response):
        result = service.search(db, SearchRequest(query='Japan food of 2018'))
    assert [item.id for item in result.results] == ['match']
    assert result.total_count == 1
    assert result.search_context.subject_query == 'food'
    assert result.search_context.location == 'Japan'


def test_place_only_natural_request_does_not_require_place_in_subject(search):
    service, db = search
    service.settings.search_intent_endpoint = 'http://127.0.0.1:8001/interpret'
    add(db, 'nz', 'A lake and mountains', 'New Zealand')
    add(db, 'mention', 'A bottle from New Zealand', 'United States')
    db.commit()
    _interpret.cache_clear()
    response = Mock()
    response.json.return_value = {
        'output': '{"subject_query":"New Zealand","location":"New Zealand","media_type":"image"}'
    }
    with patch('app.services.search_intent.httpx.post', return_value=response):
        result = service.search(db, SearchRequest(query='show me photos of new zealand'))
    assert [item.id for item in result.results] == ['nz']
    assert result.total_count == 1
    assert result.search_context.subject_query == ''


def test_explicit_filters_take_precedence():
    effective,_,_,_=resolve_search(SearchRequest(query='show me cat photos in Cuba',country='Peru',media_type='video'),SimpleNamespace())
    assert effective.country == 'Peru' and effective.media_type == 'video' and not effective.countries


def test_known_places_expand_and_unknown_places_stay_literal():
    assert 'cuba' in location_filters('Cuba')[0]
    assert 'thailand' in location_filters('Asia')[0]
    assert 'cuba' not in location_filters('Asia')[0]
    assert location_filters('Havana') == ([], 'Havana')


@pytest.mark.parametrize('output',['not JSON','{"media_type":"sql"}','{"date_from":"2024-12-31","date_to":"2024-01-01"}'])
def test_invalid_ai_output_uses_safe_local_rules(output):
    _interpret.cache_clear()
    response=Mock();response.json.return_value={'output':output}
    with patch('app.services.search_intent.httpx.post',return_value=response):
        effective,_,_,parser=resolve_search(SearchRequest(query='show me cat photos in Cuba'),SimpleNamespace(search_intent_endpoint='http://127.0.0.1:8001/interpret'))
    assert effective.query == 'cat' and parser == 'local-rules'


def test_timeout_falls_back_and_valid_model_handles_complex_subject():
    _interpret.cache_clear()
    settings=SimpleNamespace(search_intent_endpoint='http://127.0.0.1:8001/interpret')
    with patch('app.services.search_intent.httpx.post',side_effect=httpx.ReadTimeout('busy')):
        _,_,_,parser=resolve_search(SearchRequest(query='show me diving photos in Asia'),settings)
    assert parser == 'local-rules'
    _interpret.cache_clear()
    response=Mock();response.json.return_value={'output':'{"subject_query":"cat","location":"Cuba","media_type":"image"}'}
    with patch('app.services.search_intent.httpx.post',return_value=response):
        effective,_,_,parser=resolve_search(SearchRequest(query='find pictures of felines while we were in Cuba'),settings)
    assert effective.query == 'cat' and parser == 'local-qwen3-1.7b'


def test_keyword_search_bypasses_model():
    request=SearchRequest(query='bolivia')
    with patch('app.services.search_intent.httpx.post') as post:
        effective,context,_,_=resolve_search(request,SimpleNamespace())
    assert effective is request and context is None
    post.assert_not_called()


def test_temporal_filler_does_not_become_part_of_location():
    intent=rule_intent("show me cat photos in Cuba during 2017",None,date(2026,12,20))
    assert intent.location == "Cuba" and intent.subject_query == "cat"
    assert intent.date_from == date(2017,1,1)


@pytest.mark.parametrize('query',[
    'show me all cat in black color', 'show me cats in black colour',
    'show me black cat photos', 'show me cats in black',
])
def test_color_attributes_are_subjects_not_locations(search, query):
    service, db = search
    add(db,'black-cat','A black cat sitting on a chair','Cuba')
    add(db,'white-cat','A white cat on a chair','Cuba')
    add(db,'black-dog','A black dog on a chair','Cuba')
    db.commit()
    result=service.search(db,SearchRequest(query=query,sort='newest'))
    assert [item.id for item in result.results] == ['black-cat']
    assert result.search_context.location is None


def test_color_and_actual_geography_both_survive(search):
    service, db = search
    add(db,'cuba','A black cat','Cuba');add(db,'peru','A black cat','Peru')
    db.commit()
    result=service.search(db,SearchRequest(query='show me cats in black color in Cuba',sort='newest'))
    assert [item.id for item in result.results] == ['cuba']
    assert result.search_context.location == 'Cuba'


@pytest.mark.parametrize('location',[None,'black color'])
def test_model_cannot_drop_explicit_color_or_use_it_as_location(location):
    _interpret.cache_clear()
    response=Mock();response.json.return_value={'output':__import__('json').dumps({'subject_query':'cat','location':location,'media_type':'image'})}
    with patch('app.services.search_intent.httpx.post',return_value=response):
        effective,intent,_,_=resolve_search(SearchRequest(query='show me all cat in black color'),SimpleNamespace(search_intent_endpoint='http://127.0.0.1:8001/interpret'))
    assert intent.location is None and not effective.city
    assert 'black' in intent.subject_query and 'cat' in intent.subject_query


def test_black_in_real_place_name_is_preserved():
    intent=rule_intent('show me cat photos in Black Rock',None,date(2026,12,20))
    assert intent.location == 'Black Rock'


@pytest.mark.parametrize("scene", ["the sea", "the ocean", "a swimming pool", "the beach"])
def test_generic_scene_is_subject_not_geography(scene):
    intent = rule_intent(f"photo of Jance in {scene}", None, date(2026, 12, 25))
    assert intent.location is None
    assert "Jance" in intent.subject_query
    assert scene.removeprefix("the ").removeprefix("a ") in intent.subject_query


@pytest.mark.parametrize("location", [None, "the sea", "sea"])
def test_model_cannot_drop_sea_scene_or_make_it_city(location):
    _interpret.cache_clear()
    response = Mock()
    response.json.return_value = {
        "output": __import__("json").dumps({"subject_query": "Jance", "location": location})
    }
    with patch("app.services.search_intent.httpx.post", return_value=response):
        effective, intent, _, _ = resolve_search(
            SearchRequest(query="photo of Jance in the sea"),
            SimpleNamespace(search_intent_endpoint="http://127.0.0.1:8001/interpret"),
        )
    assert effective.city is None
    assert intent.location is None
    assert "sea" in intent.subject_query
    assert ["sea", "seas", "ocean", "oceans", "seawater"] in effective._subject_groups


def test_scene_and_named_location_both_survive():
    intent = rule_intent("photo of Jance in the sea in Thailand", None, date(2026, 12, 25))
    assert intent.location == "Thailand"
    assert "sea" in intent.subject_query
    for place in ["Red Sea", "Black Sea", "Ocean City", "Hong Kong"]:
        intent = rule_intent(f"photo of Jance in {place}", None, date(2026, 12, 25))
        assert intent.location == place


@pytest.mark.parametrize('description',[
    'A gray cat on a white sofa.',
    'A woman holding a brown cat. She is wearing a white shirt.',
    'A cat sitting on the floor. A white wall is behind it.',
    'A black and white cat is sitting on a chair.',
    'The cat is white and brown. Its eyes are black.',
])
def test_white_cat_requires_color_bound_to_cat(search,description):
    service,db=search
    add(db,'wrong',description,'Cuba')
    add(db,'correct','A fluffy white cat on a chair.','Cuba')
    db.commit()
    result=service.search(db,SearchRequest(query='cats in white color',sort='newest'))
    assert [item.id for item in result.results] == ['correct']


@pytest.mark.parametrize('description',['A white cat on a sofa.','A cat is white.','A cat with white fur.','A white fluffy Persian cat.'])
def test_explicit_animal_color_descriptions_match(search,description):
    service,db=search
    add(db,'match',description,'Cuba');db.commit()
    result=service.search(db,SearchRequest(query='cats in white color',sort='newest'))
    assert [item.id for item in result.results] == ['match']


def test_explicit_color_removes_contradictory_model_color():
    from app.services.search_intent import normalize_appearance
    intent=normalize_appearance(SearchContext(subject_query='black cat',location=None),'cats in white color')
    assert intent.subject_query == 'cat white'



def test_detailed_description_takes_precedence_over_short_caption(search):
    service,db=search
    add(db,'wrong','A white cat','Cuba');db.flush()
    db.get(MediaItem,'wrong').caption_dense='A gray cat beside a white wall.'
    db.commit()
    result=service.search(db,SearchRequest(query='cats in white color',sort='newest'))
    assert result.total_count == 0
